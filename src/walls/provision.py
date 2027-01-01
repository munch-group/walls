"""One-time setup, Claude Code installation and health checks."""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Tuple

from . import config as C
from . import glibc as G
from . import gitsettings, hostenv, walled
from . import launch as launch_module
from .launch import (
    NO_PRIVATE_PID,
    LaunchError,
    build_command,
    find_apptainer,
    image_path,
    prepare,
    private_pid_supported,
    supervise,
)

#: Official Claude Code installer, run inside a box with HOME = the box home folder.
INSTALL_SCRIPT = "curl -fsSL https://claude.ai/install.sh | bash"
# pipefail: a download that fails gives bash nothing to run, which bash calls success.
# What the installer printed is shown only when it failed, and its failure is kept.
INSTALL_SCRIPT = (f'set -o pipefail; f=`mktemp`; {INSTALL_SCRIPT} > "$f" 2>&1; rc=$?; '
                  '[ $rc = 0 ] || cat "$f"; rm -f "$f"; exit $rc')

def ensure_dirs(cfg: C.Config) -> List[Path]:
    """Create the place of the box homes, the scratch root and the image dir; return those created.

    The home of a folder's boxes is made at their first start (`walls.launch.make_home`).
    """
    made = []
    for p in (C.homes(), C.expand(cfg["paths"]["work"]), C.expand(cfg["paths"]["images"])):
        if not p.exists():
            p.mkdir(parents=True)
            made.append(p)
    for p in (C.homes(), C.expand(cfg["paths"]["work"])):
        os.chmod(p, 0o700)
    return made


def claude_binary(cfg: C.Config) -> Path:
    """Where Claude Code's launcher lives on the host (inside the box home folder)."""
    return C.expand(cfg["paths"]["home"]) / ".local" / "bin" / "claude"


def claude_installed(cfg: C.Config, user: Optional[str] = None) -> bool:
    """Whether Claude Code is installed in the box home folder.

    The installer makes ``~/.local/bin/claude`` a symlink to an absolute path
    under the box home (``/home/$USER/.local/share/claude/versions/<v>``).
    That target exists only inside a box, where the box home folder is mounted as
    the box home, so the link is resolved against the box home folder here.

    Parameters
    ----------
    cfg
        The effective configuration.
    user
        The user name that the box home is derived from (default: the
        current user).
    """
    link = claude_binary(cfg)
    if link.exists():
        return True
    if not link.is_symlink():
        return False
    claude_home = C.expand(cfg["paths"]["home"])
    box_home = f"/home/{user or getpass.getuser()}"
    target = os.path.normpath(os.path.join(str(link.parent), os.readlink(str(link))))
    if target != box_home and not target.startswith(box_home + os.sep):
        return False
    return (claude_home / os.path.relpath(target, box_home)).exists()


#: The first part of the name of every folder `admin_dir` gives.
ADMIN = "_walls-admin"


def admin_dir(cfg: C.Config) -> Path:
    """The folder that the box of `run_in_box` has as its ``/work``.

    One for each box home: the box writes there and runs programs of its
    home, so with a folder for all, what the box for one home left would be
    met by the box for another.
    """
    return C.expand(cfg["paths"]["work"]) / f"{ADMIN}-{C.expand(cfg['paths']['home']).name}"


def is_admin_dir(folder: str) -> bool:
    """Whether *folder* (as the relay's log names it) is one of the folders of `admin_dir`."""
    return os.path.basename(folder).startswith(ADMIN + "-")


def admin_launch(cfg: C.Config, command: Sequence[str], **kw):
    """The launch of the box that walls runs its own commands in (see `run_in_box`).

    *kw* goes to `walls.launch.build_command` (the folders of a relay).
    """
    admin = admin_dir(cfg)
    admin.mkdir(parents=True, exist_ok=True)
    plain = C.merge(cfg, {})
    plain["path"]["mount_host_path"] = False
    plain["shell"]["import_aliases"] = False
    plain["mounts"] = {"ro": [], "rw": [], "workdir": "/work"}
    kw.setdefault("aliases", [])
    return build_command(plain, admin, command=list(command), inside_walls_home=True, **kw)


def run_in_box(cfg: C.Config, script: str, **kw) -> int:
    """Run a bash *script* in a throw-away box and return its exit code.

    The box's ``/work`` is ``<work_root>/_walls-admin``; nothing else from the
    host is writable.  *kw* as for `admin_launch`.
    """
    launch = admin_launch(cfg, ["bash", "-c", script], **kw)
    prepare(launch)
    # As for any box: a session and terminal of its own.  The script sources
    # the box home's .bashrc and runs programs from there, which an earlier
    # box may have written.
    return supervise(launch.argv, env=launch.env())


def install_claude(cfg: C.Config, **kw) -> int:
    """Install Claude Code into the box home folder using the official installer."""
    return run_in_box(cfg, INSTALL_SCRIPT, **kw)


def update_claude(cfg: C.Config, **kw) -> int:
    """Update the Claude Code installed in the box home folder."""
    return run_in_box(cfg, "~/.local/bin/claude update", **kw)


class Check(NamedTuple):
    """One check of ``walls check``."""

    #: True for a passed check, False for a failed one, None for a warning.
    ok: Optional[bool]
    #: What was found, as ``subject: finding``.
    text: str
    #: What the text ends in: hosts, or commands to copy.  Each has a line of its own on a terminal.
    items: Tuple[str, ...] = ()
    #: What is said below the items.
    after: str = ""
    #: The heading it stands under, one of `GROUPS`.
    group: str = ""

    @property
    def line(self) -> str:
        """All of it on one line."""
        said = self.text + (" " + ", ".join(self.items) if self.items else "")
        return said + (". " + self.after if self.after else "")


#: The headings of ``walls check``, in their order.
GROUPS = ("This machine", "The box", "Programs of this machine in a box", "Network", "Git", "Slurm")


def _process_check(private_pid: bool) -> Tuple[Optional[bool], str]:
    """Check whether boxes on this host are separated from the host's processes."""
    if not private_pid:
        return None, ("host processes: apptainer.private_pid is off, so a box can see all "
                      "host processes and signal your own")
    supported = private_pid_supported()
    if supported is False and shutil.which("srun") and not os.environ.get("SLURM_JOB_ID"):
        return None, ("host processes: boxes cannot start on this machine, as is usual for a cluster front end. They "
                      "start in a Slurm job, as with the shell function 'claude'. To check a machine where they run: "
                      "'srun --pty walls check'")
    if supported is False:
        return False, f"host processes: {NO_PRIVATE_PID}"
    if supported is None:
        return None, ("host processes: could not test whether this host allows a box its own "
                      "process namespace (no 'unshare' program)")
    return True, "host processes: a box has its own process namespace and cannot see or signal them"


def own_listeners(run: Optional[Callable[[], str]] = None) -> Optional[List[Tuple[str, str]]]:
    """The user's own programs that listen on this host where a box could connect.

    From ``ss -H -lntxp``, which names the owning program only for the
    user's own sockets: TCP listeners and abstract unix sockets.  A unix
    socket that is a file is left out (a box reaches it only inside a
    mount).

    Returns
    -------
    :
        ``(program, where)`` pairs, where is ``port N`` or ``an abstract
        socket`` (its name is not given: it can hold anything), or None if
        ``ss`` could not be run.
    """
    try:
        # found on the safe PATH only: a folder a box can write is never searched
        text = run() if run else subprocess.run(
            [hostenv.find("ss"), "-H", "-lntxp"], capture_output=True, text=True, timeout=20,
            stdin=subprocess.DEVNULL, env=hostenv.build("plain")).stdout
    except (OSError, subprocess.SubprocessError, hostenv.HostProgramError):
        return None
    found: List[Tuple[str, str]] = []
    for line in text.splitlines():
        owner = re.search(r'users:\(\("([^"]*)",pid=\d+', line)
        fields = line.split()
        if not owner or len(fields) < 5:
            continue
        if fields[0].startswith("tcp"):
            where = "port " + fields[4].rpartition(":")[2]
        elif fields[4].startswith("@"):
            where = "an abstract socket"
        else:
            continue
        found.append((owner.group(1), where))
    return found


def _listener_check(cfg: C.Config) -> Check:
    """Say which of the user's own programs a box could connect to on this host; never a failure."""
    network = cfg["apptainer"].get("network", "host")
    allowed = cfg.get("network", {}).get("allow", [])
    if network == "none":
        return Check(True, "network: boxes have none (apptainer.network is 'none')" + (
            "; network.allow has entries, which count only with 'relay'" if allowed else ""))
    if network == "relay":
        from . import relay as R

        if not cfg["apptainer"]["private_pid"]:
            return Check(False, "network: apptainer.network is 'relay', which is refused in a box that shares the "
                           "host's processes (apptainer.private_pid is false)")
        proxy, _no = R.host_proxy(dict(os.environ))
        try:
            via = "through the proxy of this host" if proxy and R.parse_proxy(proxy) else "directly"
        except R.RelayError as exc:
            return Check(False, f"network: apptainer.network is 'relay', but {exc}")
        if not allowed:
            return Check(None, "network: boxes have none but a relay with an empty list (apptainer.network is "
                          "'relay'): 'walls net allow claude' adds what Claude Code needs")
        from . import presets as PR

        notes: List[str] = []
        allowed = PR.normal(allowed)
        lacking = [e for e in PR.PRESETS["claude"].entries if e not in allowed and e not in PR.OPTIONAL]
        if lacking:
            notes.append(f"Claude Code may not log in or update: the list lacks {', '.join(lacking)} "
                         "('walls net allow claude').")
        for entry, preset, version, why in PR.retired(allowed):
            notes.append(f"{entry} is no longer in the preset '{preset}' (since {version}: {why}); "
                         f"'walls net remove {entry}' takes it off.")
        return Check(None if notes else True, (
            f"network: boxes reach only these hosts, {via}; the box of a job has no network "
            "(apptainer.network is 'relay'):"), tuple(allowed), " ".join(notes))
    found = own_listeners()
    if found is None:
        return Check(None, "network: a box has the network of this host; could not list your own listening "
                      "programs ('ss' did not run)")
    if not found:
        return Check(True, "network: a box has the network of this host; none of your own programs listens "
                      "here right now"
                      + ("; network.allow has entries, which count only with 'relay'" if allowed else ""))
    shown = ", ".join(f"{_plain(name)} ({where})" for name, where in found[:8])
    more = f" and {len(found) - 8} more" if len(found) > 8 else ""
    return Check(None, f"network: a box has the network of this host and can connect to your own programs that "
                  f"listen here: {shown}{more}. One that asks for no password or token does what the box "
                  "tells it. 'walls config set apptainer.network none --global' takes the network away"
                  + ("; network.allow has entries, which count only with 'relay'." if allowed else "."))


def _plain(text: str) -> str:
    """A program's name with only letters, digits and a few signs kept (it is the program's to choose)."""
    return re.sub(r"[^A-Za-z0-9._+-]", "?", text)[:32]


def _glibc_check(cfg: C.Config, image: Path, path_entries: List[str],
                 probe: bool = True) -> Tuple[Optional[bool], str]:
    """Check the host ``PATH`` programs available in a box against the image's glibc.

    With *probe* false no program of the image is run: only a version
    remembered from an earlier run is used.
    """
    try:
        have = G.image_glibc(image, find_apptainer(cfg) if probe else None, env=hostenv.build("box"))
    except LaunchError:
        have = None
    if have is None:
        return None, ("host PATH: could not read the glibc version of the image, so host "
                      "programs were not checked against it")
    checked, too_new = G.programs_needing_newer(path_entries, have)
    G.remember_programs(image, path_entries, too_new)
    if too_new:
        return None, G.describe(too_new, have)
    return True, (f"host PATH: all {checked} host program(s) can run with the image's "
                  f"glibc {G.format_version(have)}")


def _identity_check(cfg: C.Config, cwd: Path) -> Tuple[Optional[bool], str]:
    """Whether git in a box has the user's name and email, as a line of `run_checks`."""
    from . import identity

    if not cfg["git"]["identity"]:
        return None, "git in a box: your name and email are not handed over (git.identity is off)"
    who = identity.read([cwd, *(os.path.expanduser(p) for p in cfg["mounts"]["rw"])])
    if who.why:
        return None, f"git in a box: your name and email are not handed over: {who.why}"
    return True, f"git in a box: commits are made as {walled.printable(who.name)} <{walled.printable(who.email)}>"


def _git_settings_check(cfg: C.Config, cwd: os.PathLike | str) -> List[str]:
    """What of the user's git settings a box can write: ``walls push`` and ``walls fetch`` refuse to run then."""
    try:
        found = gitsettings.exposed(hostenv.find("git", [cwd]), hostenv.build("git", [cwd]),
                                    lambda path: walled.writable_place(path, cfg, also=[cwd]))
    except hostenv.HostProgramError:
        return []                               # no git: nothing reads them
    except gitsettings.Unreadable as exc:
        return [f"git settings: {exc}; 'walls push' and 'walls fetch' do not run"]
    return [f"git settings: {e.said}. They can name programs for git to run on the host, so 'walls push' and "
            "'walls fetch' do not run until it is kept elsewhere" for e in found]


def _identity_overridden(cfg: C.Config) -> Optional[str]:
    """What to say when ``shell.env_pass`` hands over variables that git puts above every name, or None."""
    from . import identity

    names = [n for n in cfg["shell"]["env_pass"] if n in identity.OVERRIDING]
    if not names or not cfg["git"]["identity"]:
        return None
    return (f"git in a box: {', '.join(names)} on shell.env_pass: where they are set in your shell, git puts them "
            "above every other name and email, also those set in a project. walls hands over your name and email "
            f"without them: walls config remove shell.env_pass {' '.join(names)} (with --global if they are on the "
            "list for all folders)")


def run_checks(cfg: C.Config, cwd: Path) -> List[Check]:
    """Run the health checks, and return them in the order of `GROUPS`.

    A check that passed, one that failed, or a warning: something that works
    but that the user should know about.
    """
    machine, box, programs, network, git, slurm = GROUPS
    out: List[Check] = []

    def add(group: str, found: Tuple[Any, ...]) -> None:
        out.append(Check(*found)._replace(group=group))

    app: Optional[str] = None
    try:
        app = find_apptainer(cfg)
        ver = subprocess.run([app, "--version"], capture_output=True, text=True, timeout=20,
                             env=hostenv.build("plain"), stdin=subprocess.DEVNULL)
        add(machine, (True, f"container runtime: {app} ({ver.stdout.strip() or 'unknown version'})"))
    except (LaunchError, OSError, subprocess.SubprocessError) as exc:
        add(machine, (False, f"container runtime: {exc}"))

    img = image_path(cfg)
    add(box, (img.exists(), f"default image: {img}" + ("" if img.exists() else " (missing: run 'walls image pull')")))

    home, work = (C.expand(cfg["paths"][key]) for key in ("home", "work"))
    add(box, (True if home.is_dir() else None,
              f"home: {home}" + ("" if home.is_dir() else " (not made yet: the first box started here makes it)")))
    add(box, (work.is_dir(), f"work: {work}" + ("" if work.is_dir() else " (missing: run 'walls setup')")))

    cb = claude_binary(cfg)
    has_claude = claude_installed(cfg)
    # a warning: a box starts without it, and the first start of claude here offers to install it
    add(box, (True if has_claude else None, f"claude code: {cb}" + (
        "" if has_claude else " (missing: run 'walls claude install', or start claude here, which asks)")))

    for key in ("mounts.ro", "mounts.rw"):
        s, k = key.split(".")
        for p in cfg[s][k]:
            ok = os.path.exists(os.path.expanduser(p))
            add(box, (ok, f"{key}: {p}" + ("" if ok else " (does not exist)")))

    from . import presets

    listed = presets.normal(cfg["network"]["allow"])
    if cfg["apptainer"].get("network", "host") == "relay" and any(e in listed for e in presets.GITHUB_SENDS):
        add(network, (None, "GitHub is on the list of hosts: a box can upload what it reads to any GitHub account. To "
                          "only read from GitHub, take off the hosts (walls net remove "
                          + " ".join(e.rpartition(":")[0] for e in presets.GITHUB_SENDS if e in listed)
                          + "), then: walls config set github.read public"))

    try:
        launch = build_command(cfg, cwd, apptainer="apptainer", aliases=[], host_prompt="")
        add(box, (True, f"this folder can be walled: {launch.cwd} (box '{launch.box}')"))
        # The checks run programs of the image below (for its glibc and perl).
        # Without a keyring of its own it runs none of them, and says why.
        own = launch_module.keyring_is_our_own()
        if not own:
            add(machine, (False,
                        "session keyring: a box cannot be given one of its own on this host, so it would "
                        "share the keyring of your shell and could read the keys in it. "
                        "No box is started. The checks that run a program of the image were left out."))
        add(git, _identity_check(cfg, launch.cwd))
        overridden = _identity_overridden(cfg)
        if overridden:
            add(git, (None, overridden))
        for w in launch.warnings:
            # A folder of the host PATH that is left out is dealt with: a note.  Its programs are
            # missing in a box, nothing else; on most hosts ~/.local/bin is one (it would hide the
            # box home's own, where Claude Code is installed).
            add(programs if w.startswith("host PATH") else box,
                (None if w.startswith("host PATH: skipped ") else False, w))
        for line in launch.left_out:
            add(programs, (None, f"host programs: {line}"))
        unused = hostenv.ignored()
        if unused:
            add(machine, (None, "these variables of the container program are set in your shell and are not "
                              f"handed on to it: {', '.join(unused)}. They have no effect on a box; use "
                              "walls' own settings (mounts.ro, shell.env_pass)"))
        for dotfile in ("~/.bashrc", "~/.bash_profile", "~/.ssh/config"):
            place = walled.writable_place(os.path.expanduser(dotfile), cfg, also=[launch.cwd])
            if place and os.path.lexists(os.path.expanduser(dotfile)):
                add(machine, (None, f"{dotfile} leads into {place}, which a box can write to. walls reads it "
                                  "on the host (bash for aliases and prompt, ssh for 'walls push'): a box "
                                  "can change what runs there"))
        for line in _git_settings_check(cfg, launch.cwd):
            add(git, (None, line))
        add(machine, _process_check(launch.private_pid))
        if os.path.isdir(os.path.join(launch.cwd, ".git")):
            from . import push as push_module
            for found in push_module.runs_commands(str(launch.cwd)):
                add(git, (None, f"git in this folder: {found}. A box writes these, and they run programs when "
                                  "you use git in this folder yourself (walls push does not use them). As of "
                                  "now: a box can change them at any time."))
        add(network, _listener_check(cfg))
        if cfg["path"]["mount_host_path"]:
            add(programs, (True, f"host PATH: {len(launch.path_mounts)} read-only mount(s)"))
            if launch.path_alone:
                add(programs, (None, "host PATH: in the box without the folder they lie in, so programs there that "
                                     "need files beside bin will not work: "
                                     + ", ".join(entry for entry, _parent in launch.path_alone)
                                     + ". To put such a folder into the boxes of this folder, read-only with all it "
                                     "holds (with --global: of every folder):",
                               tuple(f"walls config add path.parents {parent}" for _entry, parent in launch.path_alone)))
            add(programs, _glibc_check(cfg, launch.image, launch.path_entries, probe=own))
        from . import broker  # imported here: only this check needs it
        add(slurm, broker.slurm_check(cfg, launch, app if own else None))
    except LaunchError as exc:
        add(box, (False, f"this folder: {exc}"))
    return sorted(out, key=lambda check: GROUPS.index(check.group))
