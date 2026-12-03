"""Building and running the Apptainer command that walls in a folder."""

from __future__ import annotations

import getpass
import hashlib
import os
import re
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

from .config import Config, config_dir, expand
from .shellenv import _is_within, capture_aliases, host_path_mounts, render_rcfile

#: Where the generated rcfile appears inside the box.
RCFILE_IN_BOX = "/walls/bashrc"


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
    path_mounts: List[str] = field(default_factory=list)
    #: Host ``PATH`` entries (real paths) appended to the box ``PATH``.
    path_entries: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def shell_command(self) -> str:
        """The argv as a copy-pasteable shell command."""
        return " ".join(shlex.quote(a) for a in self.argv)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def find_apptainer(cfg: Config) -> str:
    """Return the apptainer (or singularity) executable to use."""
    binary = cfg["apptainer"]["binary"]
    if binary != "auto":
        return binary
    for name in ("apptainer", "singularity"):
        found = shutil.which(name)
        if found:
            return found
    raise LaunchError("neither 'apptainer' nor 'singularity' was found on PATH")


def image_path(cfg: Config, name: Optional[str] = None) -> Path:
    """Resolve an image name (or path) to a ``.sif`` file path."""
    name = name or cfg["image"]["default"]
    if "/" in name or name.endswith(".sif"):
        return expand(name)
    return expand(cfg["paths"]["image_dir"]) / f"{name}.sif"


def box_names(cwd: Path) -> tuple[str, str]:
    """Return ``(display name, scratch dir name)`` for a walled folder.

    The scratch dir name carries a short hash of the full path so that two
    folders with the same basename never share scratch space.
    """
    display = cwd.name or "root"
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", display)
    digest = hashlib.sha1(str(cwd).encode()).hexdigest()[:8]
    return display, f"{safe}-{digest}"


def protected_dirs(cfg: Config) -> List[Path]:
    """Directories a walled folder must never contain (or a rw mount cover)."""
    return [
        Path(os.path.realpath(expand(cfg["paths"]["claude_home"]))),
        Path(os.path.realpath(expand(cfg["paths"]["work_root"]))),
        Path(os.path.realpath(expand(cfg["paths"]["image_dir"]))),
        Path(os.path.realpath(config_dir())),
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


def _has_content(path: Path) -> bool:
    """True if *path* exists and is anything other than an empty folder."""
    if not path.is_dir():
        return path.exists() or path.is_symlink()
    try:
        return any(path.iterdir())
    except OSError:
        return True


def _shadows_home(target: Path, box_home: str, claude_home: Path) -> Optional[str]:
    """Explain why binding *target* would break the box home, or return None.

    Inside the box, ``/home/$USER`` is the claude home.  Binding an ancestor
    of it, or a path that already exists inside the claude home (such as
    ``~/.local``, where Claude Code is installed), would hide it.  An empty
    folder in the claude home hides nothing: the container runtime leaves
    one behind as the mount point each time such a path is bound.
    """
    t = str(target)
    if _is_within(box_home, t):
        return f"{t} would cover the box home {box_home}"
    if _is_within(t, box_home) and t != box_home:
        rel = os.path.relpath(t, box_home)
        if _has_content(claude_home / rel):
            return f"{t} would hide {claude_home / rel} in the box home"
    return None


# --------------------------------------------------------------------------
# Main builder
# --------------------------------------------------------------------------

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
) -> Launch:
    """Build (without side effects) the command that starts a box in *cwd*.

    Parameters
    ----------
    cfg
        The effective configuration (see :func:`walls.config.effective`).
    cwd
        The folder to wall in.  It is mounted read-write at ``/work``.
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
        and ``shell.import_aliases`` is on, they are read from the host bash.

    Returns
    -------
    :
        A :class:`Launch` describing the command and the rcfile to write.
    """
    environ = dict(os.environ if environ is None else environ)
    user = user or getpass.getuser()
    home = Path(os.path.realpath(environ.get("HOME") or os.path.expanduser("~")))
    cwd = Path(os.path.realpath(str(cwd)))
    warnings: List[str] = []

    check_writable(cwd, cfg, home, "walled folder")

    claude_home = Path(os.path.realpath(expand(cfg["paths"]["claude_home"])))
    work_root = Path(os.path.realpath(expand(cfg["paths"]["work_root"])))
    box_home = f"/home/{user}"
    display, scratch = box_names(cwd)
    workdir = work_root / scratch
    rcfile = workdir / "walls.bashrc"
    img = image_path(cfg, image)

    # --- user mounts ------------------------------------------------------
    rw = [_resolve_existing(p, "read-write folder") for p in [*cfg["mounts"]["rw"], *extra_rw]]
    ro = [_resolve_existing(p, "read-only folder") for p in [*cfg["mounts"]["ro"], *extra_ro]]
    for p in rw:
        check_writable(p, cfg, home, "read-write mount")
    for p in rw + ro:
        why = _shadows_home(p, box_home, claude_home)
        if why:
            raise LaunchError(f"cannot mount {p}: {why}")

    # --- host PATH --------------------------------------------------------
    path_mounts: List[str] = []
    path_append: List[str] = []
    if cfg["path"]["mount_host_path"]:
        candidates, entries = host_path_mounts(
            environ.get("PATH", ""),
            cfg["path"]["exclude"],
            str(cwd),
            never_prefix=[str(home), _account_home(), box_home, str(claude_home), str(work_root)],
        )
        for m in candidates:
            why = _shadows_home(Path(m), box_home, claude_home)
            if why:
                warnings.append(f"host PATH: skipped {m}: {why}")
                continue
            path_mounts.append(m)
        covered = [str(p) for p in rw + ro] + path_mounts
        path_append = [e for e in entries if any(_is_within(e, m) for m in covered)]

    # --- aliases ----------------------------------------------------------
    if cfg["shell"]["import_aliases"]:
        if aliases is None:
            aliases = capture_aliases()
    else:
        aliases = []

    rc_text = render_rcfile(display, cfg["shell"]["prompt"], path_append, aliases)

    # --- argv -------------------------------------------------------------
    argv = [
        apptainer or find_apptainer(cfg),
        "exec",
        "--contain",
        "--cleanenv",
        "--no-mount", "bind-paths,hostfs",
        "--home", f"{claude_home}:{box_home}",
        "--workdir", str(workdir),
        "--writable-tmpfs",
        "--env", f"PREPEND_PATH={box_home}/.local/bin",
        "--env", f"BOX={display}",
    ]
    for var in cfg["shell"]["env_pass"]:
        if var in environ:
            argv += ["--env", f"{var}={environ[var]}"]
    argv += ["--bind", f"{cwd}:/work", "--pwd", "/work"]
    argv += ["--bind", f"{rcfile}:{RCFILE_IN_BOX}:ro"]
    # rw wins over ro for the same path; parents are bound before children so
    # that a nested mount is not hidden by its parent's mount.
    modes = {str(p): "ro" for p in [*map(str, ro), *path_mounts]}
    modes.update({str(p): "rw" for p in rw})
    for p in sorted(modes, key=lambda s: (s.rstrip("/").count("/"), s)):
        argv += ["--bind", f"{p}:{p}:{modes[p]}"]
    argv += list(cfg["apptainer"]["extra_args"])
    argv.append(str(img))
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
        path_mounts=path_mounts,
        path_entries=path_append,
        warnings=warnings,
    )


def prepare(launch: Launch) -> None:
    """Create the scratch dir and write the rcfile for *launch*."""
    if not launch.image.exists():
        raise LaunchError(
            f"image {launch.image} not found; run 'walls image pull' (or 'walls setup') first"
        )
    launch.workdir.mkdir(parents=True, exist_ok=True)
    launch.rcfile.write_text(launch.rcfile_text)


def execute(launch: Launch) -> None:
    """Prepare and replace the current process with the box."""
    prepare(launch)
    os.execvp(launch.argv[0], launch.argv)
