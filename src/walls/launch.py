"""Building and running the Apptainer command that walls in a folder."""

from __future__ import annotations

import ctypes
import getpass
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import hostenv, selfcheck, walled
from . import info as INFO
from .config import Config, ConfigError, check_extra_args, expand, load_raw, walls_home
from .shellenv import (
    _is_within, box_prompt, capture_host_shell, color_aliases, host_path_mounts, render_rcfile,
)

#: Where the generated rcfile appears inside the box.
RCFILE_IN_BOX = "/walls/bashrc"

#: Top-level directories the container image provides itself.  When
#: ``mounts.workdir = host`` mirrors a project at its own path, its parent
#: chain is scaffolded with empty read-only mounts; a project directly under
#: one of these cannot be scaffolded, because an empty mount would hide what
#: the box needs there, so that case is refused.
_RESERVED_TOP = frozenset({
    "bin", "sbin", "lib", "lib32", "lib64", "libx32", "usr", "etc", "var",
    "opt", "run", "proc", "sys", "dev", "boot", "root", "srv", "tmp",
    "media", "mnt", "home",
})


#: Appended to every refusal to mirror the walled folder at its host path.
_WORKDIR_HINT = (
    "To mount the folder at /work instead, run 'walls run --workdir /work', or "
    "'walls config set mounts.workdir /work' to keep that for this folder."
)


class LaunchError(Exception):
    """Raised when a box cannot or must not be started."""


@dataclass
class Launch:
    """Everything needed to start a box: the argv plus files to write first."""

    argv: List[str]
    box: str
    cwd: Path
    workdir: Path
    rcfile: Path
    rcfile_text: str
    image: Path
    #: Whether the box gets its own process and IPC namespaces.
    private_pid: bool = False
    path_mounts: List[str] = field(default_factory=list)
    #: Host ``PATH`` entries (real host paths) appended to the box ``PATH``.
    #: An entry inside the walled folder is in the box ``PATH`` at the path
    #: the folder is mounted at.
    path_entries: List[str] = field(default_factory=list)
    #: ``(entry, parent)`` for each host ``PATH`` entry ``.../bin`` that is
    #: mounted without the folder it lies in, because that folder is not
    #: named in ``path.parents``.
    path_alone: List[tuple] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    #: Empty scaffold directory tree to create before launch (host mode).
    scaffold: Optional[str] = None
    #: Every folder mounted from the host at its own path, with ``ro`` or ``rw``.
    mounts: Dict[str, str] = field(default_factory=dict)
    #: The argv up to and including the image (without the command to run).
    box_argv: List[str] = field(default_factory=list)
    #: What this launch lets a box write, as ``(real path, kind)``: written
    #: to the record of `walls.walled` before the box starts.
    record: List[tuple] = field(default_factory=list)
    #: The whole environment Apptainer is started with (`walls.hostenv`),
    #: with the values that ``--env`` would split handed over as
    #: ``APPTAINERENV_X``.
    environ: Dict[str, str] = field(default_factory=dict)
    #: What was not handed on to Apptainer, as lines for ``walls doctor``.
    left_out: List[str] = field(default_factory=list)
    #: The setting ``install.allow_writable`` (see `walls.selfcheck`).
    allow_writable_install: bool = False
    #: The setting ``launch.allow_shared_keyring``.
    allow_shared_keyring: bool = False
    #: What the box is told about itself (`walls.info`): the text of
    #: ``/walls/info/info.txt``, the folder in ``WALLS_HOME`` it is mounted
    #: from (made by `write_info`), and the setting ``claude.instructions``.
    #: The setting ``apptainer.network`` the launch was built with.
    network: str = "host"
    info_text: str = ""
    info_dir: Optional[Path] = None
    instructions: bool = False
    #: The git settings with the user's name and email, or an empty string (`walls.identity`).
    identity: str = ""

    def env(self) -> Dict[str, str]:
        """The environment to start Apptainer with."""
        return dict(self.environ) if self.environ else hostenv.build("box", [self.cwd])

    def shell_command(self) -> str:
        """The argv as a copy-pasteable shell command."""
        return " ".join(shlex.quote(a) for a in self.argv)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def find_apptainer(cfg: Config, writable: Sequence[os.PathLike | str] = ()) -> str:
    """Return the apptainer (or singularity) executable to use, as an absolute path.

    A program that lies where a box can write is never used: a box could
    have put it there, and walls would run it outside any box.  Such places
    are every folder walls has walled and every read-write mount it has
    given (the record of `walls.walled`), the box home, the boxes' scratch
    folders, the current folder and whatever *writable* names (the walled
    folder and read-write mounts of the launch being built).  A program
    counts as lying there also when a link on the way to it does.
    ``PATH`` often starts with a folder inside the walled folder (a pixi or
    conda environment); an ``apptainer`` there is passed over and the next
    one on ``PATH`` is used.

    Parameters
    ----------
    cfg
        The effective configuration.
    writable
        Further folders a box can write to.

    Raises
    ------
    LaunchError
        If no usable program is found, or ``apptainer.binary`` names one a
        box can write to.
    """
    def unsafe(path: str) -> Optional[str]:
        return walled.writable_place(path, cfg, also=[*writable, os.getcwd()])

    binary = cfg["apptainer"]["binary"]
    if binary != "auto":
        found = binary if "/" in binary else (shutil.which(binary) or binary)
        place = unsafe(found)
        if place:
            raise LaunchError(
                f"apptainer.binary is {found}, which is inside {place}, a folder a box can write to. "
                "walls does not run a container runtime from there: a box could have replaced it. "
                "Point apptainer.binary at one outside that folder.")
        return os.path.abspath(found)
    skipped: List[str] = []
    for name in ("apptainer", "singularity"):
        for folder in os.environ.get("PATH", os.defpath).split(os.pathsep):
            candidate = os.path.join(folder or ".", name)
            if not (os.path.isfile(candidate) and os.access(candidate, os.X_OK)):
                continue
            if unsafe(candidate):
                skipped.append(candidate)
                continue
            return os.path.abspath(candidate)
    if skipped:
        raise LaunchError(
            f"the only container runtime on PATH is {skipped[0]}, which is in a folder a box can write "
            "to. walls does not run it: a box could have put it there. Install apptainer outside "
            "that folder, or set apptainer.binary to one that is.")
    raise LaunchError("neither 'apptainer' nor 'singularity' was found on PATH")


def image_path(cfg: Config, name: Optional[str] = None) -> Path:
    """Resolve an image name (or path) to a ``.sif`` file path."""
    name = name or cfg["image"]["default"]
    if "/" in name or name.endswith(".sif"):
        return expand(name)
    return expand(cfg["paths"]["images"]) / f"{name}.sif"


def check_image(path: os.PathLike | str, cfg: Config, also: Sequence[os.PathLike | str] = ()) -> Path:
    """Return the real path of the image *path*, or refuse it.

    Apptainer runs whatever the image path names, and takes a folder as an
    image too.  An image where a box can write is the next box's root file
    system as that box chose it, and a link there can name any folder.  So
    an image must lie outside every place a box can write, on every step of
    resolving its path, and be a regular file.  Apptainer is given the real
    path.

    Parameters
    ----------
    path
        The image as named (see `image_path`).  It need not exist yet: a
        missing image is reported at launch, and a new one is checked by
        where it would be written.
    also
        Places a box can write that are not in the record yet.

    Raises
    ------
    LaunchError
        If the image is in a place a box can write, is not a regular file,
        or has a character in its path that Apptainer reads as a separator.
    """
    given = os.path.abspath(os.path.expanduser(str(path)))
    real = os.path.realpath(given)
    shown = walled.printable(given)
    place = walled.writable_place(given, cfg, also)
    if place:
        raise LaunchError(
            f"the image {shown} is in {place}, a folder a box can write to. A box could have put it "
            "there or changed it, and the next box would run it. Keep images in the images folder "
            f"({expand(cfg['paths']['images'])}): 'walls image pull' and 'walls image build' put them there.")
    for form in (given, real):
        bad = walled.bad_character(form)
        if bad:
            raise LaunchError(f"the image {walled.printable(form)} has {bad} in its path; rename it")
    if os.path.lexists(real) and not os.path.isfile(real):
        raise LaunchError(f"the image {shown} is not a file. walls starts boxes from .sif files only.")
    return Path(real)


def box_names(cwd: Path) -> tuple[str, str]:
    """Return ``(display name, scratch dir name)`` for a walled folder.

    The scratch dir name carries a short hash of the full path so that two
    folders with the same basename never share scratch space.
    """
    return cwd.name or "root", walled.scratch_name(cwd)


def protected_dirs(cfg: Config) -> List[Path]:
    """Directories a walled folder must never contain (or a rw mount cover)."""
    return [
        Path(os.path.realpath(expand(cfg["paths"]["home"]))),
        Path(os.path.realpath(expand(cfg["paths"]["work"]))),
        Path(os.path.realpath(expand(cfg["paths"]["images"]))),
        Path(os.path.realpath(walls_home())),
    ]


def check_writable(path: Path, cfg: Config, home: Path, what: str) -> None:
    """Refuse to give write access to ``/``, the home folder or walls' own dirs."""
    p = str(path)
    if path == Path("/"):
        raise LaunchError(f"refusing to give write access to / ({what})")
    if path == home:
        raise LaunchError(
            f"refusing to give write access to your whole home folder ({what}); "
            "cd into a project folder first"
        )
    ledger = str(Path(os.path.realpath(walls_home())) / "slurm")
    if _is_within(p, ledger):
        raise LaunchError(
            f"refusing to give write access to {p} ({what}): it is inside {ledger}, where walls "
            "keeps what jobs submitted from boxes run"
        )
    for d in protected_dirs(cfg):
        if _is_within(str(d), p):
            raise LaunchError(
                f"refusing to give write access to {p} ({what}): it contains {d}, "
                "which walls itself relies on"
            )


def _account_home() -> str:
    """The user's home from the password database (independent of ``$HOME``)."""
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError):  # pragma: no cover
        return os.path.expanduser("~")


def _resolve_existing(p: str, what: str) -> Path:
    real = Path(os.path.realpath(os.path.expanduser(p)))
    if not real.exists():
        raise LaunchError(f"{what} {p} does not exist")
    return real


def _plain(path: os.PathLike | str, what: str) -> None:
    """Refuse a path that Apptainer would read as something else."""
    bad = walled.bad_character(path)
    if bad:
        raise LaunchError(
            f"{what} {walled.printable(str(path))} has {bad} in its path. walls does not hand such a "
            "path to Apptainer, which splits a mount at commas and colons and would mount "
            "something else. Rename the folder or reach it by a plain path.")


def mount_problem(given: os.PathLike | str, cfg: Config, also: Sequence[os.PathLike | str] = (),
                  inside_walls_home: bool = False) -> Optional[str]:
    """Why the folder *given* must not be mounted, or None.

    The rules for the walled folder and for every mount the user asks for
    (`walls.walled`): no character that Apptainer reads as a separator, as
    given or as resolved; not reached through a link in a place a box can
    write; and not in or around the munge socket, Slurm's folders or
    ``WALLS_HOME``.

    Parameters
    ----------
    given
        The path as the user or the configuration gave it.
    also
        Places a box can write that are not in the record yet.
    inside_walls_home
        True for walls' own folders (the folder ``walls setup`` works in).
    """
    text = os.path.expanduser(str(given))
    real = os.path.realpath(text)
    for form in (text, real):
        bad = walled.bad_character(form)
        if bad:
            return (f"it has {bad} in its path ({walled.printable(form)}), and Apptainer splits a mount "
                    "at commas and colons. Rename the folder or reach it by a plain path")
    place = walled.through_link(text, cfg, also)
    if place:
        return (f"it is reached through a link inside {place}, a folder a box can write to. A box "
                f"could have made the link. Give the real path ({real}) if that is the folder you mean")
    near = walled.forbidden(real)
    if near and not (inside_walls_home and walled.is_within(real, near)):
        what = "walls' own folder" if near == os.path.realpath(walls_home()) else "Slurm's"
        return f"it is, is inside, or contains {near}, which is {what} and is never put into a box"
    return None


def _has_content(path: Path) -> bool:
    """True if *path* exists and is anything other than an empty folder.

    A link counts as content and is not followed: boxes write the box home,
    and a link there says nothing about what a mount would hide.
    """
    if path.is_symlink() or not path.is_dir():
        return path.exists() or path.is_symlink()
    try:
        return any(path.iterdir())
    except OSError:
        return True


#: Where the host's time zones are kept; ``/etc/localtime`` is a link into it.
_ZONEINFO = "/usr/share/zoneinfo/"


def time_zone(environ: Dict[str, str], localtime: str = "/etc/localtime") -> Optional[str]:
    """The name of the host's time zone, for ``TZ`` in a box, or None.

    A box runs on UTC by itself: its image has no ``/etc/localtime`` of the
    host.  The name is ``TZ`` when that is set to a zone name, else the zone
    that ``/etc/localtime`` links to.  Only a plain zone name such as
    ``Europe/Copenhagen`` is taken: ``TZ`` may also name a file (``:/path``),
    which would be another file in the box.  The image needs the zone's
    file; without it the box stays on UTC.
    """
    name = environ.get("TZ", "")
    if not name:
        try:
            target = os.path.realpath(localtime)
        except OSError:
            return None
        if _ZONEINFO not in target:
            return None
        name = target.split(_ZONEINFO, 1)[1]
    return name if re.fullmatch(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+){0,2}", name) else None


def _shadows_home(target: Path, box_home: str, claude_home: Path) -> Optional[str]:
    """Explain why binding *target* would break the box home, or return None.

    Inside the box, ``/home/$USER`` is the box home folder.  Binding an ancestor
    of it, or a path that already exists inside the box home folder (such as
    ``~/.local``, where Claude Code is installed), would hide it.  An empty
    folder in the box home folder hides nothing: the container runtime leaves
    one behind as the mount point each time such a path is bound.
    """
    t = str(target)
    if _is_within(box_home, t):
        return f"{t} would cover the box home {box_home}"
    if _is_within(t, box_home) and t != box_home:
        rel = os.path.relpath(t, box_home)
        part = claude_home
        for name in Path(rel).parts[:-1]:
            part = part / name
            if part.is_symlink():      # made by a box: not followed, and counted as content
                return f"{t} would hide {part} in the box home"
        if _has_content(claude_home / rel):
            return f"{t} would hide {claude_home / rel} in the box home"
    return None


# --------------------------------------------------------------------------
# Main builder
# --------------------------------------------------------------------------

@dataclass
class Mounts:
    """What a box gets mounted beside its own folders (see `work_out_mounts`)."""

    rw: List[Path] = field(default_factory=list)
    ro: List[Path] = field(default_factory=list)
    path_mounts: List[str] = field(default_factory=list)
    path_append: List[str] = field(default_factory=list)
    alone: List[tuple] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    #: With *keep_going*: ``(setting, entry, why)`` for each mount that cannot be made.
    refused: List[Tuple[str, str, str]] = field(default_factory=list)
    #: ``(setting, entry as written, real path)`` for each mount that is asked for.
    asked: List[Tuple[str, str, str]] = field(default_factory=list)


def work_out_mounts(cfg: Config, cwd: Path, environ: Dict[str, str], user: Optional[str] = None,
                    extra_rw: Sequence[str] = (), extra_ro: Sequence[str] = (), keep_going: bool = False) -> Mounts:
    """The folders a box started in *cwd* gets mounted: those asked for, and those of the host ``PATH``.

    Parameters
    ----------
    extra_rw, extra_ro
        Mounts of the command line, beside those of the configuration.
    keep_going
        Note a mount that cannot be made in ``refused`` and go on, for the
        menu, which looks at settings without starting a box.

    Raises
    ------
    LaunchError
        For the first mount that cannot be made, unless *keep_going*.
    """
    home = Path(os.path.realpath(environ.get("HOME") or os.path.expanduser("~")))
    box_home = f"/home/{user or getpass.getuser()}"
    claude_home = Path(os.path.realpath(expand(cfg["paths"]["home"])))
    work_root = Path(os.path.realpath(expand(cfg["paths"]["work"])))
    out = Mounts()
    warnings, path_mounts, alone = out.warnings, out.path_mounts, out.alone

    def refuse(key: str, entry: str, why: str) -> None:
        if not keep_going:
            raise LaunchError(why)
        if not any((k, e) == (key, entry) for k, e, _ in out.refused):
            out.refused.append((key, entry, why))

    for key, what, given, found in (("mounts.rw", "read-write folder", [*cfg["mounts"]["rw"], *extra_rw], out.rw),
                                    ("mounts.ro", "read-only folder", [*cfg["mounts"]["ro"], *extra_ro], out.ro)):
        for p in given:
            try:
                real = _resolve_existing(p, what)
            except LaunchError as exc:
                refuse(key, str(p), str(exc))
                continue
            found.append(real)
            out.asked.append((key, str(p), str(real)))
    rw, ro = out.rw, out.ro
    for key, entry, path in out.asked:
        if key == "mounts.rw":
            try:
                check_writable(Path(path), cfg, home, "read-write mount")
            except LaunchError as exc:
                refuse(key, entry, str(exc))
    # A box of this launch can write its read-write mounts as well: a link
    # there is no better than one in the walled folder.
    for key, entry, _path in out.asked:
        why = mount_problem(entry, cfg, also=[cwd, *rw])
        if why:
            refuse(key, entry, f"cannot mount {walled.printable(entry)}: {why}")
    for key, entry, path in out.asked:
        why = _shadows_home(Path(path), box_home, claude_home)
        if why:
            refuse(key, entry, f"cannot mount {path}: {why}")

    # --- host PATH --------------------------------------------------------
    if cfg["path"]["mount_host_path"]:
        followed: List[str] = []
        for raw in environ.get("PATH", "").split(os.pathsep):
            if not raw or not os.path.isabs(raw) or raw in followed:
                continue
            shown = walled.printable(raw)
            bad = walled.bad_character(raw) or walled.bad_character(os.path.realpath(raw))
            if bad:
                if os.path.isdir(raw):
                    warnings.append(f"host PATH: skipped {shown}: it has {bad} in its path")
                continue
            place = walled.leaves_its_place(raw, cfg, also=[cwd, *rw])
            if place:
                warnings.append(
                    f"host PATH: skipped {shown}: it is a link, or goes through one, that leads out "
                    f"of {place}, a folder a box can write to. A box could have made the link, and "
                    f"walls would mount where it leads ({walled.printable(os.path.realpath(raw))})")
                continue
            followed.append(raw)
        candidates, entries = host_path_mounts(
            os.pathsep.join(followed),
            cfg["path"]["exclude"],
            str(cwd),
            never_prefix=[str(home), _account_home(), box_home, str(claude_home), str(work_root)],
            parents=[os.path.realpath(str(expand(p))) for p in cfg["path"]["parents"]],
            left_out=alone,
        )
        for m in candidates:
            why = _shadows_home(Path(m), box_home, claude_home)
            if why:
                warnings.append(f"host PATH: skipped {m}: {why}")
                continue
            near = walled.forbidden(m)
            if near:
                warnings.append(f"host PATH: skipped {m}: it is, is inside, or contains {near}, "
                                "which is never put into a box")
                continue
            path_mounts.append(m)
        covered = [str(cwd)] + [str(p) for p in rw + ro] + path_mounts
        # a parent that is mounted anyway (asked for, or with another entry) is not missing
        out.alone = [(e, parent) for e, parent in alone
                     if e in path_mounts and not any(_is_within(parent, m) for m in covered)]
        out.path_append = [e for e in entries if any(_is_within(e, m) for m in covered)]
    return out


def build_command(
    cfg: Config,
    cwd: os.PathLike | str,
    extra_ro: Sequence[str] = (),
    extra_rw: Sequence[str] = (),
    command: Sequence[str] = (),
    image: Optional[str] = None,
    *,
    apptainer: Optional[str] = None,
    environ: Optional[dict] = None,
    user: Optional[str] = None,
    aliases: Optional[List[str]] = None,
    host_prompt: Optional[str] = None,
    slurm_bin: Optional[str] = None,
    slurm_run: Optional[str] = None,
    net_bin: Optional[str] = None,
    net_run: Optional[str] = None,
    pass_env: bool = True,
    inside_walls_home: bool = False,
    job: bool = False,
    identity: str = "",
) -> Launch:
    """Build the command that starts a box in *cwd*.

    Nothing is started and nothing of the box is written.  The one side
    effect is that the record of what boxes can write is filled from
    earlier versions' files the first time (see `walls.walled.seed`): the
    checks made here ask that record.

    Parameters
    ----------
    cfg
        The effective configuration (see :func:`walls.config.effective`).
    cwd
        The folder to wall in.  It is mounted read-write at its own host
        path by default (``mounts.workdir = host``, so absolute paths match
        inside and outside the box), or at the absolute path given by
        ``mounts.workdir``.  A folder that cannot be mounted at its own
        path is refused with a `LaunchError`; there is no fallback.
    extra_ro, extra_rw
        Extra folders to mount read-only / read-write at their real paths,
        on top of ``mounts.ro`` / ``mounts.rw`` in the configuration.
    command
        Command to run in the box.  Empty means an interactive bash.
    image
        Image name or path; defaults to ``image.default``.
    apptainer, environ, user, aliases
        Overrides for the executable, the host environment, the user name
        and the imported aliases (mainly for testing).  If *aliases* is None
        and ``shell.import_aliases`` or ``shell.import_color_aliases`` is on,
        they are read from the host bash; with only the latter, just the
        aliases that add a colour option are kept.
    host_prompt
        The host's ``PS1`` (mainly for testing).  If None and
        ``shell.prompt`` is ``host``, it is read from the host bash.

    identity
        The git settings with the user's name and email (the text of
        `walls.identity.Identity`), or an empty string for none.
    slurm_bin, slurm_run
        Host folders to mount read-only at ``/walls/slurm/bin`` (put first
        on the box ``PATH``) and ``/walls/slurm/run``: the Slurm commands of
        a box with Slurm access and the folder with the broker's socket
        (see `walls.broker`).
    job
        The launch is for the box of a Slurm job: what the box is told
        about itself (`walls.info`) says so.
    net_bin, net_run
        With ``apptainer.network = relay``: the host folders of a running
        relay (see `walls.relay`), mounted read-only at ``/walls/net/bin``
        and ``/walls/net/run``.  Without them such a box has no network at
        all, which is what the box of a job gets.
    pass_env
        If False, the variables in ``shell.env_pass`` are not passed in (a
        batch job has no terminal to take them from).
    inside_walls_home
        True when *cwd* is a folder of walls' own inside ``WALLS_HOME`` (the
        one ``walls setup`` works in); any other folder there is refused.

    Returns
    -------
    :
        A :class:`Launch` describing the command and the rcfile to write.
    """
    environ = dict(os.environ if environ is None else environ)
    user = user or getpass.getuser()
    seed_record()
    try:
        check_extra_args(list(cfg["apptainer"]["extra_args"]))
    except ConfigError as exc:
        raise LaunchError(str(exc)) from exc
    home = Path(os.path.realpath(environ.get("HOME") or os.path.expanduser("~")))
    given_cwd = os.path.abspath(str(cwd))
    cwd = Path(os.path.realpath(str(cwd)))
    warnings: List[str] = []

    check_writable(cwd, cfg, home, "walled folder")
    why = mount_problem(given_cwd, cfg, inside_walls_home=inside_walls_home)
    if why:
        raise LaunchError(f"cannot wall {walled.printable(given_cwd)}: {why}")

    claude_home = Path(os.path.realpath(expand(cfg["paths"]["home"])))
    work_root = Path(os.path.realpath(expand(cfg["paths"]["work"])))
    box_home = f"/home/{user}"
    display, scratch = box_names(cwd)
    workdir = work_root / scratch
    rcfile = workdir / "walls.bashrc"
    img = check_image(image_path(cfg, image), cfg, also=[cwd])
    for path, what in ((claude_home, "the box home"), (work_root, "the scratch root"), (workdir, "the scratch folder")):
        _plain(path, what)
        near = None if walled.is_within(str(path), os.path.realpath(walls_home())) else walled.forbidden(path)
        if near:
            raise LaunchError(f"{what} ({path}) is, is inside, or contains {near}, which is never put into a box")
    _plain(box_home, "the home folder in the box")
    if cfg["mounts"]["workdir"] != "host":
        _plain(cfg["mounts"]["workdir"], "mounts.workdir")
    for path in (slurm_bin, slurm_run):
        if path and not path.startswith("<"):       # a dry run names a placeholder
            _plain(path, "the folder of the Slurm commands for the box")

    # --- user mounts and host PATH ------------------------------------------
    worked = work_out_mounts(cfg, cwd, environ, user=user, extra_rw=extra_rw, extra_ro=extra_ro)
    rw, ro, path_mounts, path_append = worked.rw, worked.ro, worked.path_mounts, worked.path_append
    alone = worked.alone
    warnings += worked.warnings
    # An entry inside the walled folder is at another path in the box when the
    # folder is not mounted at its own path.
    work_mount = cfg["mounts"]["workdir"]
    path_in_box = path_append
    if work_mount != "host":
        path_in_box = [
            os.path.normpath(os.path.join(work_mount, os.path.relpath(e, cwd)))
            if _is_within(e, str(cwd)) else e
            for e in path_append
        ]

    # --- aliases and prompt -----------------------------------------------
    import_all = cfg["shell"]["import_aliases"]
    want_aliases = import_all or cfg["shell"]["import_color_aliases"]
    want_prompt = cfg["shell"]["prompt"] == "host"
    if (want_aliases and aliases is None) or (want_prompt and host_prompt is None):
        # one bash start for both
        read_aliases, read_prompt = capture_host_shell(also=[cwd, *rw], environ=environ)
        aliases = read_aliases if aliases is None else aliases
        host_prompt = read_prompt if host_prompt is None else host_prompt
    if not want_aliases:
        aliases = []
    elif not import_all:
        aliases = color_aliases(aliases)

    prompt = box_prompt(cfg["shell"]["prompt"], cfg["shell"]["prompt_prefix"], host_prompt)
    rc_text = render_rcfile(display, prompt, path_in_box, aliases,
                            path_prepend=[*(["/walls/slurm/bin"] if slurm_bin else []), INFO.INFO_IN_BOX + "/bin"])

    # --- argv -------------------------------------------------------------
    argv = [
        apptainer or find_apptainer(cfg, [cwd, *rw, claude_home, work_root]),
        "exec",
        # Always a user namespace, never Apptainer's setuid mode: it is what
        # keeps a box from reading host files through /proc/<pid>/root.
        "--userns",
        "--contain",
        "--cleanenv",
        "--no-mount", "bind-paths,hostfs",
        "--home", f"{claude_home}:{box_home}",
        "--workdir", str(workdir),
        "--writable-tmpfs",
        "--env", f"PREPEND_PATH={box_home}/.local/bin",
        "--env", f"BOX={display}",
        "--env", "WALLS_BOX=1",
    ]
    zone = time_zone(environ)
    if zone:
        argv += ["--env", f"TZ={zone}"]
    handed: Dict[str, str] = {}
    for var in cfg["shell"]["env_pass"] if pass_env else []:
        if var == "TZ" and zone:
            continue
        if var not in environ:
            continue
        value = environ[var]
        if hostenv.holds_login(var, value):
            continue   # said once below, for every way such a variable could reach the box
        if var in hostenv.PROXY and cfg["apptainer"].get("network", "host") != "host":
            continue
        if not value.isprintable() or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
            warnings.append(f"shell.env_pass: {walled.printable(var)} is not passed into the box: its "
                            "name or value has a character that cannot be handed over safely")
        elif any(c in value for c in ',"\\'):
            # --env takes NAME=value pairs separated by commas: such a value
            # would be cut, and what follows read as further variables.
            handed[var] = value
        else:
            argv += ["--env", f"{var}={value}"]
    if identity:        # in the argv and not in `handed`: the box of a job keeps only the argv
        argv += ["--env", f"GIT_CONFIG_SYSTEM={INFO.INFO_IN_BOX}/{INFO.IDENTITY_FILE}"]
    # With mounts.workdir = "host" (the default) the walled folder is mounted
    # read-write at its own host path, so absolute paths match inside and
    # outside the box.  A folder that cannot be mounted there is refused:
    # there is no fallback to another mount point.  Any ancestor the box does not
    # already provide is scaffolded as an empty, read-only mount, so a stray
    # write to a parent fails loudly instead of landing in the throwaway
    # overlay and vanishing on exit.  The walled folder itself joins the bind
    # set below (read-write), after its scaffold.
    scaffold_leaf: Optional[str] = None
    if work_mount == "host":
        work_at = str(cwd)
        why = _shadows_home(cwd, box_home, claude_home)
        if why:
            raise LaunchError(
                f"cannot mount the walled folder at its own path: {why}. {_WORKDIR_HINT}"
            )
        # A folder that is, or lies under, a top-level directory the image
        # provides itself cannot be mounted at its own path: the mount (or
        # its scaffold) would hide what the box needs there.  The box home is
        # under /home but is the box's own, so folders in it are fine.
        top = Path(*cwd.parts[:2])
        if top.name in _RESERVED_TOP and not _is_within(str(cwd), box_home):
            where = "is" if cwd == top else "lives under"
            raise LaunchError(
                f"cannot mount {cwd} at its own path: it {where} the system "
                f"directory {top}, which the box provides itself. {_WORKDIR_HINT}"
            )
        # "/" and the box home already exist in the box, so a project directly
        # under either needs no scaffold.  Otherwise scaffold the ancestor
        # whose own parent already exists (found by walking up to it).
        known = {"/", box_home}
        if str(cwd.parent) not in known:
            anc = cwd
            while str(anc.parent) not in known:
                anc = anc.parent
            why = _shadows_home(anc, box_home, claude_home)
            if why:
                raise LaunchError(
                    f"cannot mount the walled folder at its own path: {why}. {_WORKDIR_HINT}"
                )
            rel = cwd.relative_to(anc.parent)
            scaffold_leaf = str(workdir / "scaffold" / rel)
            argv += ["--bind", f"{workdir / 'scaffold' / rel.parts[0]}:{anc}:ro"]
    else:
        work_at = work_mount
        argv += ["--bind", f"{cwd}:{work_at}"]
    argv += ["--pwd", work_at]
    argv += ["--bind", f"{rcfile}:{RCFILE_IN_BOX}:ro"]
    if slurm_bin:
        argv += ["--bind", f"{slurm_bin}:/walls/slurm/bin:ro"]
    if slurm_run:
        argv += ["--bind", f"{slurm_run}:/walls/slurm/run:ro"]
    # rw wins over ro for the same path; parents are bound before children so
    # that a nested mount is not hidden by its parent's mount.  In "host" mode
    # the walled folder joins this set too, after its read-only scaffold above.
    modes = {str(p): "ro" for p in [*map(str, ro), *path_mounts]}
    modes.update({str(p): "rw" for p in rw})
    if work_mount == "host":
        modes[str(cwd)] = "rw"
    for p in sorted(modes, key=lambda s: (s.rstrip("/").count("/"), s)):
        argv += ["--bind", f"{p}:{p}:{modes[p]}"]
    if cfg["apptainer"]["private_pid"]:
        # Own process and IPC namespaces: host processes are neither visible
        # nor signalable.  Where the host does not allow a new /proc mount
        # the box is not started (see prepare); there is no fallback.
        argv += ["--pid", "--ipc"]
    network = cfg["apptainer"].get("network", "host")
    no_network = network != "host"          # "none", and "relay": the relay is reached through a socket file
    relayed = network == "relay" and net_run is not None
    if network == "relay" and not cfg["apptainer"]["private_pid"]:
        raise LaunchError(RELAY_SHARED_PID)
    if no_network:
        # Before the extra arguments, none of which may speak of the network then.
        named = [a for a in cfg["apptainer"]["extra_args"]
                 if a.split("=", 1)[0] in ("--net", "--network", "--network-args", "--dns")]
        if named:
            raise LaunchError(f"apptainer.network is '{network}', and apptainer.extra_args has {named[0]}: "
                              "the two cannot be combined. Remove it from apptainer.extra_args.")
        argv += ["--net", "--network", "none"]
    if relayed:
        from . import relay as R

        argv += ["--bind", f"{net_run}:{R.RUN_IN_BOX}:ro", "--bind", f"{net_bin}:{R.BIN_IN_BOX}:ro"]
        handed.update(R.BOX_ENV)
    from . import ghread

    if ghread.in_force(cfg) and not job:
        # Nothing the box sees may hold the GitHub login, no variable passed in may carry a token
        # or another CA, and no GitHub host may be tunnelled past the filter.
        try:
            ghread.check_box(cfg, environ, [str(cwd), *modes, str(claude_home)],
                             cfg["shell"]["env_pass"] if pass_env else [],
                             cfg.get("network", {}).get("allow", []))
        except ghread.SetupError as exc:
            raise LaunchError(str(exc)) from None
        if relayed:
            handed.update(ghread.box_env(R.RUN_IN_BOX))
    # What the box is told about itself (`walls.info`): two folders in
    # WALLS_HOME that are named by their content and never rewritten.
    from . import __version__

    from . import presets as PRESETS

    logins = sorted(name for name, value in environ.items() if hostenv.holds_login(name, value))
    listed = PRESETS.normal(cfg.get("network", {}).get("allow", []))
    reads_github = relayed and ghread.in_force(cfg) and not job
    filtered = {f"{h}:443" for h in ghread.INTERCEPTED} if reads_github else set()
    facts = INFO.Facts(
        folder=str(cwd), folder_in_box=work_at,
        rw=[p for p, mode in modes.items() if mode == "rw" and (p != str(cwd) or work_at != str(cwd))],
        parents_empty=scaffold_leaf is not None and not any(
            walled.is_within(str(cwd), p) and p != str(cwd) for p in modes),
        proxies_left_out=[] if no_network else logins,
        ro=[p for p, mode in modes.items() if mode == "ro"],
        home_in_box=box_home, own_home=bool(cfg["paths"].get("own_home")),
        network="none" if job and no_network else network,
        allow=[e for e in listed if e not in filtered] if network == "relay" and not job else [],
        presets=[(name, preset.label) for name, preset in PRESETS.PRESETS.items()
                 if name != "github" and PRESETS.state(name, listed) != "all"]
        if network == "relay" and not job else [],
        github=cfg["github"]["read"] if reads_github else "",
        github_repos=list(cfg["github"]["repos"]) if cfg["github"]["read"] == "list" else [],
        github_public=bool(cfg["github"]["public"]),
        github_offered=relayed and not job and not reads_github and PRESETS.state("github", listed) != "all",
        slurm=bool(slurm_bin) and not job, job=job,
        private_pid=bool(cfg["apptainer"]["private_pid"]),
        identity=bool(identity),
        image=img.name, version=__version__, path_alone=[str(entry) for entry, _parent in alone])
    info_text = INFO.render(facts)
    instructions = bool(cfg.get("claude", {}).get("instructions", True))
    info_dir = INFO.folder_for(Path(os.path.realpath(walls_home())) / "info", info_text, instructions,
                               identity)
    # It is handed to Apptainer like every other mount, and later boxes and
    # jobs read it: a plain path, no link on the way, and nowhere a box writes.
    _plain(info_dir, "the folder of what a box is told about itself (in WALLS_HOME)")
    told = str(info_dir.parent)
    if os.path.lexists(told) and os.path.realpath(told) != told:
        raise LaunchError(f"{walled.printable(told)} is a link. walls keeps what boxes are told about "
                          "themselves there and does not write through a link; remove it.")
    for place in (cwd, *rw, claude_home, work_root):
        if walled.is_within(told, str(place)):
            raise LaunchError(
                f"{walled.printable(told)}, where walls keeps what boxes are told about themselves, is "
                f"inside {walled.printable(str(place))}, which a box can write. Move that folder out of "
                "WALLS_HOME/info (paths.home, paths.work or the mount).")
    argv += ["--bind", f"{info_dir / 'info'}:{INFO.INFO_IN_BOX}:ro"]
    if instructions:
        argv += ["--bind", f"{info_dir / 'claude'}:{INFO.CLAUDE_IN_BOX}:ro"]
    argv += list(cfg["apptainer"]["extra_args"])
    argv.append(str(img))
    # Apptainer's own environment: built from a list, so that nothing set in
    # the shell (APPTAINER_BIND would add mounts no check here knows of)
    # reaches it.  Singularity reads the hand-over under its own prefix.
    prefix = "SINGULARITYENV_" if os.path.basename(argv[0]).startswith("singularity") else "APPTAINERENV_"
    left_out: List[str] = []
    if logins and not relayed:
        warnings.append(f"{', '.join(logins)} not passed into the box: the value holds a login for the "
                        "proxy (text before an '@'), which the box could read. A box that needs the "
                        "proxy has no way through it until the proxy is given without a login")
    if no_network:
        # a proxy is of no use to a box without network
        environ = {k: v for k, v in environ.items() if k not in hostenv.PROXY}
    box_env = hostenv.build("box", [cwd, *rw], environ,
                            extra={prefix + k: v for k, v in handed.items()}, left_out=left_out)
    box_argv = list(argv)
    if relayed:
        # walls-net starts the listener in the box, then becomes the command
        argv += ["perl", f"{R.BIN_IN_BOX}/walls-net"]
    if command:
        argv += ["bash", "-c", f'. {RCFILE_IN_BOX}; exec "$@"', "walls", *command]
    else:
        argv += ["bash", "--rcfile", RCFILE_IN_BOX, "-i"]

    return Launch(
        argv=argv,
        box=display,
        cwd=cwd,
        workdir=workdir,
        rcfile=rcfile,
        rcfile_text=rc_text,
        image=img,
        private_pid=bool(cfg["apptainer"]["private_pid"]),
        path_mounts=path_mounts,
        path_entries=path_append,
        path_alone=alone,
        warnings=warnings,
        scaffold=scaffold_leaf,
        mounts=dict(modes),
        box_argv=box_argv,
        record=[(str(cwd), "folder"), *((str(p), "rw") for p in rw),
                (str(claude_home), "home"), (str(work_root), "work")],
        environ=box_env,
        left_out=left_out,
        allow_writable_install=bool(cfg.get("install", {}).get("allow_writable", False)),
        allow_shared_keyring=bool(cfg.get("launch", {}).get("allow_shared_keyring", False)),
        network=network,
        info_text=info_text,
        info_dir=info_dir,
        instructions=instructions,
        identity=identity,
    )


def write_info(launch: Launch) -> None:
    """Make the folders a box of *launch* is told about itself from (see `walls.info`).

    Raises
    ------
    LaunchError
        If they cannot be made.
    """
    if launch.info_dir is None:
        return
    try:
        INFO.write(launch.info_dir, launch.info_text, launch.instructions, launch.identity)
    except OSError as exc:
        raise LaunchError(f"cannot write what the box is told about itself: {exc}") from exc


def seed_record() -> None:
    """Fill the record of what boxes can write from earlier versions' files, once.

    Failure is not reported here: a record that cannot be written stops the
    launch in `prepare`, with the reason.
    """
    try:
        walled.seed(load_raw())
    except (OSError, ConfigError):
        pass


#: The same for a box with a limited network (``apptainer.network = relay``): the
#: ways around a private process namespace are not named, because the relay is
#: refused without one and the next advice would be to give up the limit.
NO_PRIVATE_PID_RELAY = (
    "Start walls on a compute node: 'srun --pty walls run'. (A box with a limited network cannot start on "
    "this host: it does not let a box have its own process list, which is typical for a cluster front "
    "end. apptainer.network is 'relay'.)")

#: Why a box with its own process namespace cannot be started on this host.
NO_PRIVATE_PID = (
    "this host does not let a box have its own process namespace: a new /proc cannot be "
    "mounted here (typical for a cluster front end, where files are mounted over parts of "
    "/proc). Start the box on a host that allows it, such as a compute node "
    "('srun --pty walls run'). To start it here anyway, in a box that can see all host "
    "processes and signal your own, use 'walls run --no-private-pid' or "
    "'walls config set apptainer.private_pid false --global'."
)


def private_pid_supported(timeout: float = 20.0) -> Optional[bool]:
    """Whether this host lets a user namespace mount a new ``/proc``.

    That is what a box with its own process namespace needs.  The kernel
    refuses it when files are mounted over parts of the host's ``/proc``.
    The answer comes from trying it with ``unshare``, outside any container.

    Returns
    -------
    :
        True or False, or None if it could not be tried (no ``unshare``
        program, or it did not finish).
    """
    try:
        unshare = hostenv.find("unshare")
    except hostenv.HostProgramError:
        return None
    true = next((p for p in ("/usr/bin/true", "/bin/true") if os.path.exists(p)), None)
    if true is None:
        return None
    try:
        res = subprocess.run(
            [unshare, "-Urpf", "--mount-proc", true],     # by path: not looked up in the new namespace
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=hostenv.build("plain"),
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return res.returncode == 0


#: Number of the ``keyctl`` system call per machine type.
_KEYCTL_SYSCALL = {"x86_64": 250, "aarch64": 219, "ppc64le": 271, "s390x": 280}
_KEYCTL_JOIN_SESSION_KEYRING = 1

#: Printed when the box could not be given a session keyring of its own.
KEYRING_WARNING = (
    "could not give the box its own session keyring; it can read the keys in the "
    "session keyring of this shell (a Kerberos ticket kept there, for example)"
)


#: Said when a box is not started because it would share the keyring.
KEYRING_REFUSAL = (
    "could not give the box a session keyring of its own (this machine or its kernel refuses the "
    "call). The box would share the session keyring of this shell and could read the keys in it, "
    "a Kerberos ticket kept there for example, so it is not started. To start boxes with the "
    "shared keyring anyway: 'walls config set launch.allow_shared_keyring true' (for boxes of this folder; with --global for all folders)."
)

_keyring_done: Optional[bool] = None
_keyring_warned = False


def own_keyring(allow_shared: bool = False) -> bool:
    """Give this process a new session keyring, once, or refuse to go on.

    Called before the first program from an image runs (the probes that ask
    an image for its glibc or perl run before the box is prepared), and
    again harmlessly when the box is.  Everything walls starts afterwards,
    the host's ``bash -ic`` included, has the empty keyring too.

    Parameters
    ----------
    allow_shared
        The setting ``launch.allow_shared_keyring``: when the keyring cannot
        be replaced, warn once and go on.

    Returns
    -------
    :
        True if this process has a keyring of its own.

    Raises
    ------
    LaunchError
        If the keyring could not be replaced and *allow_shared* is false.
    """
    global _keyring_warned
    if keyring_is_our_own():
        return True
    if not allow_shared:
        raise LaunchError(KEYRING_REFUSAL)
    if not _keyring_warned:
        _keyring_warned = True
        print(f"walls: warning: {KEYRING_WARNING}", file=sys.stderr)
    return False


def keyring_is_our_own() -> bool:
    """Replace the session keyring if that was not tried yet, and say whether it worked.

    Prints nothing and refuses nothing: for ``walls doctor``, which has to
    go on and explain.
    """
    global _keyring_done
    if _keyring_done is None:
        _keyring_done = fresh_session_keyring()
    return _keyring_done


def fresh_session_keyring() -> bool:
    """Replace this process's session keyring with a new, empty one.

    A box started afterwards inherits the empty keyring.  Without this it
    inherits the session keyring of the shell that started walls and can
    read every key reachable from it, such as a Kerberos ticket cache
    (``KEYRING:persistent``) linked there: the user namespace does not stop
    that, because the keys come with the process, not with its user id.

    Returns
    -------
    :
        True if the keyring was replaced, False if this machine type is not
        known or the kernel refused (no keyring support, or the call is
        filtered, as in some containers).
    """
    nr = _KEYCTL_SYSCALL.get(platform.machine())
    if nr is None:
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.syscall(nr, _KEYCTL_JOIN_SESSION_KEYRING, None) > 0
    except (OSError, AttributeError):
        return False


#: What a new box home gets as its ``.bashrc``.
BASHRC_STUB = """\
# The home of walls boxes (this folder is $HOME inside the box).
# walls sources this file first and then sets the prompt, PATH and aliases
# for the box, so per-box settings belong in 'walls config', not here.
"""


def make_home(path: os.PathLike | str) -> bool:
    """Make the box home *path* if it is not there, with a first ``.bashrc``; whether it was made.

    A home that exists is left as it is, its ``.bashrc`` too: a box can
    write there, so the file is only ever created anew and a link in its
    place is never followed.

    Raises
    ------
    LaunchError
        If the place is a link or not a folder.
    """
    home = Path(path)
    if os.path.islink(home) or (os.path.lexists(home) and not home.is_dir()):
        raise LaunchError(f"the box home {walled.printable(str(home))} is a link or not a folder; the box is "
                          "not started")
    if home.is_dir():
        return False
    home.mkdir(parents=True, mode=0o700)
    os.chmod(home, 0o700)
    try:
        fd = os.open(home / ".bashrc", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except OSError:
        return True
    with os.fdopen(fd, "w") as fh:
        fh.write(BASHRC_STUB)
    return True


def prepare(launch: Launch) -> None:
    """Check that *launch* can start, create its scratch dir and write its rcfile.

    The process also gets a new, empty session keyring, which the box then
    inherits (see `fresh_session_keyring`); a warning is printed if that
    fails.

    Raises
    ------
    LaunchError
        If the image is missing, or if the box is to have its own process
        namespace and this host does not allow that.  If the host could not
        be tested, the box is started and Apptainer decides.
    """
    rw_mounts = [m for m, mode in launch.mounts.items() if mode == "rw" and m != str(launch.cwd)]
    why = selfcheck.install_problem(hostenv.checker([launch.cwd, *rw_mounts], cwd=False), rw_mounts,
                                    allow=launch.allow_writable_install)
    if why:
        raise LaunchError(why)
    if not launch.image.exists():
        raise LaunchError(
            f"image {launch.image} not found; run 'walls image pull' (or 'walls setup') first"
        )
    if os.path.realpath(launch.image) != str(launch.image) or not launch.image.is_file():
        raise LaunchError(f"the image {launch.image} is not a file of its own (a link or a folder); "
                          "the box is not started")
    if launch.private_pid and private_pid_supported() is False:
        raise LaunchError(NO_PRIVATE_PID_RELAY if launch.network == "relay" else NO_PRIVATE_PID)
    # The last look before Apptainer: time has passed since the command was
    # built (the host's bash was asked for aliases, an image was probed), and
    # other boxes run meanwhile.  Every folder to mount must still be its own
    # real path.
    for source in dict.fromkeys([str(launch.cwd), *launch.mounts]):
        if os.path.realpath(source) != source or not os.path.isdir(source):
            raise LaunchError(
                f"{walled.printable(source)} was a folder when walls looked a moment ago and is now a "
                "link or gone. Something is changing it; the box is not started.")
    try:
        for path, kind in launch.record:
            walled.add(path, kind, again=True)
    except OSError as exc:
        raise LaunchError(
            f"cannot write the record of what boxes can write ({walled.record_dir()}): {exc}. "
            "walls does not start a box it cannot record: later checks rely on it.") from exc
    for path, kind in launch.record:
        if kind == "home":
            make_home(path)
    launch.workdir.mkdir(parents=True, exist_ok=True)
    if launch.scaffold:
        # Empty read-only mount points for the mirrored project's parents,
        # including the project's own mount point (the deepest dir).
        Path(launch.scaffold).mkdir(parents=True, exist_ok=True)
    # The box writes below the scratch folder (its /tmp and /var/tmp are
    # there).  Nothing walls uses there may be a link: Apptainer would mount,
    # and walls would write, where it leads.
    scratch = str(launch.workdir)
    for part in (scratch, *(os.path.join(scratch, n) for n in ("tmp", "var_tmp", "scaffold")),
                 *([launch.scaffold] if launch.scaffold else [])):
        if os.path.lexists(part) and (os.path.realpath(part) != part or not os.path.isdir(part)):
            raise LaunchError(
                f"{walled.printable(part)} in the box's scratch folder is a link or not a folder. walls "
                "made it as a plain folder; remove it (or the scratch folder) and start again.")
    write_plain(launch.rcfile, launch.rcfile_text)
    write_info(launch)
    own_keyring(launch.allow_shared_keyring)


def write_plain(path: os.PathLike | str, text: str) -> None:
    """Write *text* to the file *path* without following a link at *path*.

    Raises
    ------
    LaunchError
        If *path* is a link or cannot be written.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    except OSError as exc:
        raise LaunchError(f"cannot write {path}: {exc.strerror} (walls does not write through a link)") from exc
    with os.fdopen(fd, "w") as fh:
        fh.write(text)


#: Seconds a box gets to end by itself after walls was told to terminate or
#: lost its terminal, before everything left in it is killed.
STOP_GRACE = 5.0


#: Helper programs Apptainer runs beside a box to provide its file system.
#: They are never signalled: the box's files would vanish under it.  They end
#: by themselves when the box does.
#: Seconds a helper gets to end by itself once the box is gone.
HELPER_GRACE = 2.0
_RUNTIME_HELPERS = ("squashfuse", "fuse-overlayfs", "fuse2fs", "fusermount", "gocryptfs")


def descendants(pid: int, helpers: bool = False) -> List[int]:
    """Return the processes below *pid* (children, their children, ...), nearest first.

    Read from ``/proc``.  A process that has cut loose from its parent (a
    daemon) is not found.  Apptainer's file system helpers are left out,
    unless *helpers* is true.  They are known by name only, and a program in
    a box can take such a name.
    """
    parents: Dict[int, List[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as fh:
                # the name is in brackets and may hold anything; the fields follow it
                head, tail = fh.read().rsplit(b")", 1)
            ppid = int(tail.split()[1])
            name = head.split(b"(", 1)[1].decode("utf-8", "replace")
        except (OSError, ValueError, IndexError):
            continue
        if not helpers and name.startswith(_RUNTIME_HELPERS):
            continue
        parents.setdefault(ppid, []).append(int(entry))
    found: List[int] = []
    queue = [pid]
    while queue:
        children = parents.get(queue.pop(0), [])
        found += children
        queue += children
    return found


#: Said when the relay is asked for in a box that shares the host's processes.
RELAY_SHARED_PID = (
    "apptainer.network is 'relay', and this box would share the host's processes (--no-private-pid, or "
    "apptainer.private_pid false). Such a box could signal the relay, so walls does not start it. Start the "
    "box on a host where it gets a process namespace of its own, a compute node for example: "
    "'srun --pty walls run'.")


def start_guard() -> Tuple[Optional[subprocess.Popen], int]:
    """Start the process that ends a box when walls is gone, and return it with the pipe to it.

    walls ends its box when it is told to stop (`supervise`).  Killed with
    KILL, or by the kernel when memory runs out, it is told nothing, and the
    box would run on with nobody beside it.  The guard is a small process in
    a session of its own that holds the reading end of a pipe.  walls writes
    the box's process to it and, at a normal end, the word ``done``.  When
    the pipe closes without that word, walls has died, and the guard ends
    the box as walls would have.

    This is for accidents.  A box that shares the host's processes
    (``--no-private-pid``) can kill the guard as it can kill walls.

    Returns
    -------
    :
        ``(the guard, the writing end of the pipe)``, or ``(None, -1)`` if
        it could not be started; the box then runs without one.
    """
    try:
        read_end, write_end = os.pipe()
    except OSError:
        return None, -1
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "from walls.launch import guard_main; guard_main(int(sys.argv[2]), float(sys.argv[3]))")
    parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        guard = subprocess.Popen([sys.executable, "-I", "-c", code, parent, str(read_end), str(STOP_GRACE)],
                                 pass_fds=(read_end,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")
    except OSError:
        os.close(read_end)
        os.close(write_end)
        return None, -1
    os.close(read_end)
    os.set_inheritable(write_end, False)
    return guard, write_end


def guard_main(fd: int, grace: float) -> None:
    """The guard's whole life: wait for the pipe to close, then end the box unless walls said ``done``."""
    import signal
    import time

    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(signum, signal.SIG_IGN)      # it outlives walls and the terminal
    data = b""
    with os.fdopen(fd, "rb", buffering=0) as pipe:
        while True:
            chunk = pipe.read(4096)
            if not chunk:
                break
            data += chunk
    lines = data.decode("ascii", "replace").split("\n")
    if "done" in lines or not lines[0].strip():
        return
    try:
        pid, started = lines[0].split()
        pid = int(pid)
    except ValueError:
        return
    if _start_time(pid) != started:
        return                                     # the box is gone, and the number may be another's by now
    inside = [(p, _start_time(p)) for p in [pid, *descendants(pid, helpers=False)]]
    named = [(p, _start_time(p)) for p in descendants(pid, helpers=True) if p not in [q for q, _ in inside]]
    pids = [p for p, _ in inside]
    _signal_all(pids, signal.SIGTERM)
    _signal_all(pids, signal.SIGHUP)
    _signal_all(pids[1:], signal.SIGCONT)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and _start_time(pid) == started:
        time.sleep(0.1)
    left = [p for p, t in inside[1:] if t is not None and _start_time(p) == t]
    _signal_all(dict.fromkeys([*left, *descendants(pid)]), signal.SIGKILL)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and _start_time(pid) == started:
        time.sleep(0.1)
    if _start_time(pid) == started:
        _signal_all([pid], signal.SIGKILL)
    time.sleep(HELPER_GRACE)
    _signal_all([p for p, t in named if t is not None and _start_time(p) == t], signal.SIGKILL)


def _start_time(pid: int) -> Optional[str]:
    """When *pid* started, as the kernel records it (None if it is gone or a zombie)."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            fields = fh.read().rsplit(b")", 1)[1].split()
        return None if fields[0] == b"Z" else fields[19].decode()
    except (OSError, IndexError):
        return None


def _signal_all(pids: Iterable[int], signum: int) -> None:
    for p in pids:
        try:
            os.kill(p, signum)
        except OSError:
            pass


#: Run in the child between the new session and the box: makes the
#: pseudo-terminal the controlling terminal and hands over to the program.
#: A program of its own, not code run in the forked walls process: walls may
#: have threads by then (the Slurm broker), and running Python between fork
#: and exec in a process with threads is not safe.
_CTTY_HELPER = (
    "import fcntl, os, sys, termios\n"
    "fd = int(sys.argv[1])\n"
    "os.setsid()\n"
    "fcntl.ioctl(fd, termios.TIOCSCTTY, 0)\n"
    "os.close(fd)\n"
    "os.execv(sys.argv[2], sys.argv[2:])\n"
)


class _Relay:
    """A pseudo-terminal between the terminal walls runs on and a box.

    The box must not hold the terminal walls was started from.  Where the
    kernel lets a program put characters into the input of its controlling
    terminal, a box could type a command there and end itself, and the
    shell that started walls would run the command.  Redirecting does not
    help: the controlling terminal comes with the session and can be opened
    as ``/dev/tty``.

    So the box runs in a session of its own.  If any of walls' standard
    input, output and error is a terminal, the box gets a pseudo-terminal
    made here as its controlling terminal and in place of each of those
    three that is a terminal; the others are passed on unchanged, so that
    ``walls run -- cmd > file`` stays exact.  walls copies the bytes between
    the real terminal and the pseudo-terminal.

    The real terminal is put into raw mode meanwhile: keys such as Ctrl-C
    and Ctrl-Z go to the pseudo-terminal as bytes and act on the programs
    in the box, as they would have on the shared terminal.  When walls is
    not in the foreground (``walls run -- cmd &``) it leaves the terminal's
    modes and the keyboard alone and only copies output.
    """

    def __init__(self) -> None:
        import pty
        import termios

        self.ttys = [fd for fd in (0, 1, 2) if os.isatty(fd)]
        #: where the box's output is written: the first of stdout, stderr that is a terminal
        self.out = next((fd for fd in (1, 2) if fd in self.ttys), None)
        self.keyboard: Optional[int] = None
        self._opened: Optional[int] = None
        self._saved = None
        if 0 in self.ttys:
            self.keyboard = 0
        else:
            # `x | walls run -- less`: the program reads keys from /dev/tty, which
            # is the pseudo-terminal now, so the keys have to be passed to it.
            try:
                self._opened = self.keyboard = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
            except OSError:
                self.keyboard = None
        self.master, self.slave = pty.openpty()
        real = self.ttys[0]
        try:
            termios.tcsetattr(self.slave, termios.TCSANOW, termios.tcgetattr(real))
        except termios.error:
            pass
        self.resize()
        if self.keyboard is not None and not self._foreground(self.keyboard):
            self.keyboard = None

    @staticmethod
    def _foreground(fd: int) -> bool:
        try:
            return os.tcgetpgrp(fd) == os.getpgrp()
        except OSError:
            return False

    def resize(self) -> None:
        """Give the pseudo-terminal the size of the real terminal."""
        import fcntl
        import termios

        try:
            size = fcntl.ioctl(self.ttys[0], termios.TIOCGWINSZ, b"\0" * 8)
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, size)
        except OSError:
            pass

    def stdio(self) -> Dict[str, int]:
        """The standard input, output and error of the box."""
        names = ("stdin", "stdout", "stderr")
        return {name: (self.slave if fd in self.ttys else fd) for fd, name in enumerate(names)}

    def raw(self) -> None:
        """Put the keyboard's terminal into raw mode (undone by `restore`)."""
        import termios
        import tty

        if self.keyboard is None:
            return
        try:
            self._saved = termios.tcgetattr(self.keyboard)
            tty.setraw(self.keyboard, termios.TCSANOW)
        except termios.error:
            self._saved = None

    def restore(self) -> None:
        """Give the terminal its modes back and discard input that is waiting.

        What a box makes the terminal answer (to a query it printed) would
        otherwise be read by the shell as typed.
        """
        import termios

        if self.keyboard is not None and self._saved is not None:
            try:
                termios.tcsetattr(self.keyboard, termios.TCSADRAIN, self._saved)
                termios.tcflush(self.keyboard, termios.TCIFLUSH)
            except termios.error:
                pass
        self._saved = None
        for fd in (self.master, self._opened):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _write(self, fd: int, data: bytes) -> bool:
        while data:
            try:
                data = data[os.write(fd, data):]
            except InterruptedError:
                continue
            except OSError:
                return False
        return True

    def pump(self, proc: "subprocess.Popen[bytes]") -> None:
        """Copy bytes both ways until the box has ended and its output is out."""
        import select

        keyboard = self.keyboard
        while True:
            watch = [self.master] + ([keyboard] if keyboard is not None else [])
            try:
                ready, _, _ = select.select(watch, [], [], 0.2)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                return
            if keyboard in ready:
                try:
                    data = os.read(keyboard, 4096)
                except InterruptedError:
                    data = None
                except OSError:
                    data = b""
                if data == b"":
                    keyboard = None          # the terminal is gone; the box hears of it by signal
                elif data and not self._write(self.master, data):
                    keyboard = None
            if self.master in ready:
                try:
                    data = os.read(self.master, 65536)
                except InterruptedError:
                    continue
                except OSError:
                    return                   # every holder of the other end is gone
                if not data:
                    return
                if self.out is not None:
                    self._write(self.out, data)
            elif proc.poll() is not None:
                return                       # ended, and nothing more came within the wait


def supervise(argv: Sequence[str], grace: Optional[float] = None,
              env: Optional[Dict[str, str]] = None) -> int:
    """Run the box as a child, wait for it, and return its exit code.

    The box runs in a session of its own and never holds the terminal walls
    was started from (see `_Relay`).  Without any terminal it has no
    controlling terminal at all.

    walls stays alive beside the box so that the box ends when walls is told
    to: Apptainer on its own does not see to that.  It passes a signal on to
    the program it started only, and an interactive shell ignores a request
    to terminate; a hang-up it does not pass on at all.

    * Interrupt and quit: on a terminal, Ctrl-C and Ctrl-\\ reach the box as
      keys through the pseudo-terminal, which signals the foreground program
      there.  When walls itself gets the signal (no terminal, or ``kill``),
      it passes it on to the box's process group.
    * On a request to terminate or a hang-up, every process in the box gets
      that signal and a hang-up (which ends an interactive shell).  What is
      still there after *grace* seconds is killed.

    Parameters
    ----------
    argv
        The Apptainer command.
    grace
        Seconds between asking and killing (default `STOP_GRACE`).
    env
        The environment of the command (default: that of walls).

    Returns
    -------
    :
        The box's exit code, or 128 plus the signal number if it was ended
        by a signal.
    """
    import signal
    import threading
    import time

    grace = STOP_GRACE if grace is None else grace
    relay = _Relay() if any(os.isatty(fd) for fd in (0, 1, 2)) else None
    guard, guard_pipe = start_guard()

    def tell_guard(text: str, close: bool = False) -> None:
        nonlocal guard_pipe
        if guard_pipe < 0:
            return
        try:
            os.write(guard_pipe, text.encode())
        except OSError:
            pass
        if close:
            os.close(guard_pipe)
            guard_pipe = -1

    try:
        if relay is None:
            proc = subprocess.Popen(list(argv), env=env, start_new_session=True)
        else:
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-c", _CTTY_HELPER, str(relay.slave), *argv],
                    env=env, pass_fds=(relay.slave,), **relay.stdio())
            except BaseException:
                relay.restore()
                raise
            finally:
                os.close(relay.slave)
    except BaseException:
        tell_guard("done\n", close=True)
        raise
    tell_guard(f"{proc.pid} {_start_time(proc.pid)}\n")
    stopping = threading.Event()
    stopper: List[threading.Thread] = []

    def stop(signum: int) -> None:
        # Listed before anything is signalled: once a process is gone, the
        # ones below it no longer lead back to the box.
        inside = [(p, _start_time(p)) for p in [proc.pid, *descendants(proc.pid)]]
        pids = [p for p, _ in inside]
        # What goes by a helper's name: left alone while the box runs, and
        # ended last (a program of the box can call itself squashfuse).
        named = [(p, _start_time(p)) for p in descendants(proc.pid, helpers=True) if p not in pids]
        _signal_all(pids, signum)
        if signum != signal.SIGHUP:
            _signal_all(pids, signal.SIGHUP)
        _signal_all(pids[1:], signal.SIGCONT)  # a stopped process acts on nothing
        if proc.poll() is None:
            try:
                proc.wait(grace)
            except subprocess.TimeoutExpired:
                pass
        # Kill what is left, from the inside out: with its own process
        # namespace the box goes when its first process does, and Apptainer
        # then cleans up.  A process id is only used if it is still the same
        # process as when it was listed.
        left = [p for p, started in inside[1:] if started is not None and _start_time(p) == started]
        _signal_all(dict.fromkeys([*left, *descendants(proc.pid)]), signal.SIGKILL)
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            proc.kill()
        # The box is gone, and a real helper ends by itself now.  What still
        # goes by a helper's name after that is killed.
        deadline = time.monotonic() + HELPER_GRACE
        while time.monotonic() < deadline and any(_start_time(p) == t for p, t in named if t is not None):
            time.sleep(0.1)
        _signal_all([p for p, t in named if t is not None and _start_time(p) == t], signal.SIGKILL)

    def on_stop(signum: int, _frame: object) -> None:
        if not stopping.is_set():
            stopping.set()
            # not in the handler itself: it waits, and proc.wait() below must go on
            stopper.append(threading.Thread(target=stop, args=(signum,), daemon=True))
            stopper[0].start()

    def pass_on(signum: int, _frame: object) -> None:
        # The box is in a session of its own, so a signal for walls' process
        # group no longer reaches it by itself.
        try:
            os.killpg(proc.pid, signum)
        except OSError:
            pass

    def on_resize(_signum: int, _frame: object) -> None:
        if relay is not None:
            relay.resize()

    # Handlers, not SIG_IGN: an ignored signal would stay ignored in the box.
    handlers = {signal.SIGINT: pass_on, signal.SIGQUIT: pass_on,
                signal.SIGTERM: on_stop, signal.SIGHUP: on_stop}
    if relay is not None:
        handlers[signal.SIGWINCH] = on_resize
    old = {s: signal.signal(s, h) for s, h in handlers.items()}
    try:
        if relay is not None:
            relay.raw()
            relay.pump(proc)
        rc = proc.wait()
        if stopper:
            # the stop is not over when the box's first process is: it ends what is left
            stopper[0].join(2 * grace + HELPER_GRACE + 5)
    finally:
        if relay is not None:
            relay.restore()
        for s, h in old.items():
            signal.signal(s, h)
        if proc.poll() is not None:
            tell_guard("done\n", close=True)   # the box is over: nothing for the guard to do
            if guard is not None:
                try:
                    guard.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        # else: walls is leaving with the box still there (an error on the way); the guard ends it
    return rc if rc >= 0 else 128 - rc


def execute(launch: Launch, broker: Optional[object] = None) -> None:
    """Prepare and start the box, and exit with its exit code when it ends.

    walls stays alive as the parent of the box (see `supervise`).  With a
    *broker* (a `walls.broker.Broker`, for a box with Slurm access) it also
    serves the box's Slurm requests meanwhile.
    """
    prepare(launch)
    env = launch.env()
    if broker is None:
        sys.exit(supervise(launch.argv, env=env))
    broker.start()  # type: ignore[attr-defined]
    sys.exit(broker.run_box(launch.argv, env=env))  # type: ignore[attr-defined]
