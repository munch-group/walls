"""One-time setup, Claude Code installation and health checks."""

from __future__ import annotations

import getpass
import os
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from . import config as C
from . import glibc as G
from .launch import (
    NO_PRIVATE_PID,
    LaunchError,
    build_command,
    find_apptainer,
    image_path,
    prepare,
    private_pid_supported,
)

#: Official Claude Code installer, run inside a box with HOME = the claude home.
INSTALL_SCRIPT = "curl -fsSL https://claude.ai/install.sh | bash"

BASHRC_STUB = """\
# Shared by all walls boxes (this folder is $HOME inside every box).
# walls sources this file first and then sets the prompt, PATH and aliases
# for the box, so per-box settings belong in 'walls config', not here.
"""


def ensure_dirs(cfg: C.Config) -> List[Path]:
    """Create the claude home, scratch root and image dir; return those created.

    Also gives the claude home a ``.bashrc`` if it has none.  The claude home
    is writable from inside every box, so that file is only ever created
    anew: an existing one is left alone, and a symlink there is never
    followed, since a program in a box could point it outside the box.
    """
    made = []
    for key in ("claude_home", "work_root", "image_dir"):
        p = C.expand(cfg["paths"][key])
        if not p.exists():
            p.mkdir(parents=True)
            made.append(p)
    for key in ("claude_home", "work_root"):
        os.chmod(C.expand(cfg["paths"][key]), 0o700)
    bashrc = C.expand(cfg["paths"]["claude_home"]) / ".bashrc"
    try:
        fd = os.open(bashrc, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        pass  # a file, or a symlink (even a dangling one): not ours to touch
    else:
        with os.fdopen(fd, "w") as fh:
            fh.write(BASHRC_STUB)
    return made


def claude_binary(cfg: C.Config) -> Path:
    """Where Claude Code's launcher lives on the host (inside the claude home)."""
    return C.expand(cfg["paths"]["claude_home"]) / ".local" / "bin" / "claude"


def claude_installed(cfg: C.Config, user: Optional[str] = None) -> bool:
    """Whether Claude Code is installed in the claude home.

    The installer makes ``~/.local/bin/claude`` a symlink to an absolute path
    under the box home (``/home/$USER/.local/share/claude/versions/<v>``).
    That target exists only inside a box, where the claude home is mounted as
    the box home, so the link is resolved against the claude home here.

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
    claude_home = C.expand(cfg["paths"]["claude_home"])
    box_home = f"/home/{user or getpass.getuser()}"
    target = os.path.normpath(os.path.join(str(link.parent), os.readlink(str(link))))
    if target != box_home and not target.startswith(box_home + os.sep):
        return False
    return (claude_home / os.path.relpath(target, box_home)).exists()


def run_in_box(cfg: C.Config, script: str) -> int:
    """Run a bash *script* in a throw-away box and return its exit code.

    The box's ``/work`` is ``<work_root>/_walls-admin``; nothing else from the
    host is writable.
    """
    admin = C.expand(cfg["paths"]["work_root"]) / "_walls-admin"
    admin.mkdir(parents=True, exist_ok=True)
    plain = C.merge(cfg, {})
    plain["path"]["mount_host_path"] = False
    plain["shell"]["import_aliases"] = False
    plain["mounts"] = {"ro": [], "rw": []}
    launch = build_command(plain, admin, command=["bash", "-c", script])
    prepare(launch)
    return subprocess.call(launch.argv)


def install_claude(cfg: C.Config) -> int:
    """Install Claude Code into the claude home using the official installer."""
    return run_in_box(cfg, INSTALL_SCRIPT)


def update_claude(cfg: C.Config) -> int:
    """Update the Claude Code installed in the claude home."""
    return run_in_box(cfg, "~/.local/bin/claude update")


def _process_check(private_pid: bool) -> Tuple[Optional[bool], str]:
    """Check whether boxes on this host are separated from the host's processes."""
    if not private_pid:
        return None, ("host processes: apptainer.private_pid is off, so a box can see all "
                      "host processes and signal your own")
    supported = private_pid_supported()
    if supported is False:
        return False, f"host processes: {NO_PRIVATE_PID}"
    if supported is None:
        return None, ("host processes: could not test whether this host allows a box its own "
                      "process namespace (no 'unshare' program)")
    return True, "host processes: a box has its own process namespace and cannot see or signal them"


def _glibc_check(cfg: C.Config, image: Path, path_entries: List[str]) -> Tuple[Optional[bool], str]:
    """Check the host ``PATH`` programs available in a box against the image's glibc."""
    try:
        have = G.image_glibc(image, find_apptainer(cfg))
    except LaunchError:
        have = None
    if have is None:
        return None, ("host PATH: could not read the glibc version of the image, so host "
                      "programs were not checked against it")
    checked, too_new = G.programs_needing_newer(path_entries, have)
    if too_new:
        return None, G.describe(too_new, have)
    return True, (f"host PATH: all {checked} host program(s) can run with the image's "
                  f"glibc {G.format_version(have)}")


def doctor(cfg: C.Config, cwd: Path) -> List[Tuple[Optional[bool], str]]:
    """Run health checks and return ``(ok, message)`` pairs.

    ``ok`` is True for a passed check, False for a failed one and None for a
    warning: something that works but that the user should know about.
    """
    out: List[Tuple[Optional[bool], str]] = []

    try:
        app = find_apptainer(cfg)
        ver = subprocess.run([app, "--version"], capture_output=True, text=True, timeout=20)
        out.append((True, f"container runtime: {app} ({ver.stdout.strip() or 'unknown version'})"))
    except (LaunchError, OSError, subprocess.SubprocessError) as exc:
        out.append((False, f"container runtime: {exc}"))

    img = image_path(cfg)
    out.append((img.exists(), f"default image: {img}" + ("" if img.exists() else " (missing: run 'walls image pull')")))

    for key in ("claude_home", "work_root"):
        p = C.expand(cfg["paths"][key])
        out.append((p.is_dir(), f"{key}: {p}" + ("" if p.is_dir() else " (missing: run 'walls setup')")))

    cb = claude_binary(cfg)
    has_claude = claude_installed(cfg)
    out.append((has_claude, f"claude code: {cb}" + ("" if has_claude else " (missing: run 'walls claude install')")))

    for key in ("mounts.ro", "mounts.rw"):
        s, k = key.split(".")
        for p in cfg[s][k]:
            ok = os.path.exists(os.path.expanduser(p))
            out.append((ok, f"{key}: {p}" + ("" if ok else " (does not exist)")))

    try:
        launch = build_command(cfg, cwd, apptainer="apptainer", aliases=[])
        out.append((True, f"this folder can be walled: {launch.cwd} (box '{launch.box}')"))
        for w in launch.warnings:
            out.append((False, w))
        out.append(_process_check(launch.private_pid))
        if cfg["path"]["mount_host_path"]:
            out.append((True, f"host PATH: {len(launch.path_mounts)} read-only mount(s)"))
            out.append(_glibc_check(cfg, launch.image, launch.path_entries))
    except LaunchError as exc:
        out.append((False, f"this folder: {exc}"))
    return out
