"""One-time setup, Claude Code installation and health checks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import List, Tuple

from . import config as C
from .launch import LaunchError, build_command, find_apptainer, image_path, prepare

#: Official Claude Code installer, run inside a box with HOME = the claude home.
INSTALL_SCRIPT = "curl -fsSL https://claude.ai/install.sh | bash"

BASHRC_STUB = """\
# Shared by all walls boxes (this folder is $HOME inside every box).
# walls sources this file first and then sets the prompt, PATH and aliases
# for the box, so per-box settings belong in 'walls config', not here.
"""


def ensure_dirs(cfg: C.Config) -> List[Path]:
    """Create the claude home, scratch root and image dir; return those created."""
    made = []
    for key in ("claude_home", "work_root", "image_dir"):
        p = C.expand(cfg["paths"][key])
        if not p.exists():
            p.mkdir(parents=True)
            made.append(p)
    for key in ("claude_home", "work_root"):
        os.chmod(C.expand(cfg["paths"][key]), 0o700)
    bashrc = C.expand(cfg["paths"]["claude_home"]) / ".bashrc"
    if not bashrc.exists():
        bashrc.write_text(BASHRC_STUB)
    return made


def claude_binary(cfg: C.Config) -> Path:
    """Where Claude Code's launcher lives on the host (inside the claude home)."""
    return C.expand(cfg["paths"]["claude_home"]) / ".local" / "bin" / "claude"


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


def doctor(cfg: C.Config, cwd: Path) -> List[Tuple[bool, str]]:
    """Run health checks and return ``(ok, message)`` pairs."""
    out: List[Tuple[bool, str]] = []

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
    out.append((cb.exists(), f"claude code: {cb}" + ("" if cb.exists() else " (missing: run 'walls claude install')")))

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
        if cfg["path"]["mount_host_path"]:
            n = len(launch.path_mounts)
            out.append((True, f"host PATH: {n} read-only mount(s); binaries built against a "
                              "newer glibc than the image's may not run in the box"))
    except LaunchError as exc:
        out.append((False, f"this folder: {exc}"))
    return out
