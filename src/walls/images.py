"""Managing the Apptainer/Singularity ``.sif`` images that boxes run in."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .config import Config, expand
from .launch import find_apptainer, image_path


def image_dir(cfg: Config) -> Path:
    """Return the directory where named images are stored."""
    return expand(cfg["paths"]["image_dir"])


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
    return cmd + [str(image_path(cfg, name)), source]


def build_command(
    cfg: Config, deffile: str, name: str, fakeroot: bool = False, force: bool = False
) -> List[str]:
    """Return the command that builds *deffile* into the image called *name*."""
    cmd = [find_apptainer(cfg), "build"]
    if fakeroot:
        cmd.append("--fakeroot")
    if force:
        cmd.append("--force")
    return cmd + [str(image_path(cfg, name)), str(expand(deffile))]


def run(cmd: List[str]) -> int:
    """Run *cmd* (creating the image dir first) and return its exit code."""
    Path(cmd[-2]).parent.mkdir(parents=True, exist_ok=True)
    return subprocess.call(cmd)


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
