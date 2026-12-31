"""Managing the Apptainer/Singularity ``.sif`` images that boxes run in."""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from . import hostenv
from .config import Config, expand
from .launch import check_image, find_apptainer, image_path, supervise


def image_dir(cfg: Config) -> Path:
    """Return the directory where named images are stored."""
    return expand(cfg["paths"]["images"])


def list_images(cfg: Config) -> List[Tuple[str, Path, int]]:
    """Return ``(name, path, size in bytes)`` for every ``.sif`` in the image dir."""
    d = image_dir(cfg)
    if not d.is_dir():
        return []
    return [(p.stem, p, p.stat().st_size) for p in sorted(d.glob("*.sif"))]


def pull_command(cfg: Config, source: str, name: str, force: bool = False) -> List[str]:
    """Return the command that pulls *source* into the image called *name*."""
    cmd = [find_apptainer(cfg), "pull"]
    if force:
        cmd.append("--force")
    return cmd + [str(check_image(image_path(cfg, name), cfg)), source]


def build_command(
    cfg: Config, deffile: str, name: str, fakeroot: bool = False, force: bool = False
) -> List[str]:
    """Return the command that builds *deffile* into the image called *name*."""
    cmd = [find_apptainer(cfg), "build"]
    if fakeroot:
        cmd.append("--fakeroot")
    if force:
        cmd.append("--force")
    return cmd + [str(check_image(image_path(cfg, name), cfg)), str(expand(deffile))]


def run(cmd: List[str]) -> int:
    """Run *cmd* (creating the image dir first) and return its exit code.

    A build runs the sections of a definition file as the user, and a pull
    runs helper programs; neither gets the terminal walls was started from
    (see `walls.launch.supervise`).  Ctrl-C still stops it.
    """
    Path(cmd[-2]).parent.mkdir(parents=True, exist_ok=True)
    return supervise(cmd, env=hostenv.build("image"))


def run_quietly(cmd: List[str]) -> Tuple[int, str]:
    """Run *cmd* like `run`, but without any terminal, and return its exit code and what it printed."""
    Path(cmd[-2]).parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(cmd, env=hostenv.build("image"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        said = proc.communicate()[0]
    except BaseException:                      # Ctrl-C: it is not in the terminal's group, so it is told here
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
        proc.wait()
        raise
    return proc.returncode, said.decode("utf-8", "replace")


def human_size(n: int) -> str:
    """Format a byte count, e.g. ``1.4 GB``."""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{n} B"  # pragma: no cover


def resolve_existing(cfg: Config, name: Optional[str]) -> Path:
    """Return the path of image *name*, or raise FileNotFoundError."""
    p = image_path(cfg, name)
    if not p.exists():
        raise FileNotFoundError(p)
    return p
