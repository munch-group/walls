"""glibc compatibility between host programs and the image a box runs in.

A program built on the host runs in a box only if the image's glibc is at
least as new as the newest glibc symbol version the program asks for.  This
module reads that requirement from ELF files (without running them), finds
the glibc version of the host and of an image, and lists the programs on the
host ``PATH`` that the image cannot run.
"""

from __future__ import annotations

import json
import os
import re
import stat
import struct
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import hostenv

from .config import cache_dir

#: A glibc version as ``(major, minor)``, e.g. ``(2, 34)``.
Version = Tuple[int, int]

_VERSION_RE = re.compile(r"(\d+)\.(\d+)")
_SYMBOL_VERSION_RE = re.compile(rb"GLIBC_(\d+)\.(\d+)")

#: Section type of ``.gnu.version_r``, the versions a program needs.
_SHT_GNU_VERNEED = 0x6FFFFFFE

#: Largest string table read from one program (they are a few KB in practice).
_MAX_STRTAB = 16 << 20
#: Bounds on the section table: the size of one entry (64 in a real file)
#: and of the whole table.  The largest programs have a few thousand sections.
_MAX_SHENTSIZE = 256
_MAX_SECTION_TABLE = 4 << 20
#: How many files of one ``PATH`` folder are looked at.
MAX_PROGRAMS_PER_FOLDER = 20000


def parse_version(text: str) -> Optional[Version]:
    """Return the first ``major.minor`` in *text* (e.g. ``"glibc 2.34"``), or None."""
    m = _VERSION_RE.search(text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def format_version(version: Version) -> str:
    """Format a version tuple, e.g. ``(2, 34)`` as ``"2.34"``."""
    return f"{version[0]}.{version[1]}"


def host_glibc() -> Optional[Version]:
    """Return the host's glibc version, or None if the host does not use glibc."""
    try:
        text = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (AttributeError, ValueError, OSError):
        return None
    return parse_version(text) if text.startswith("glibc") else None


# --------------------------------------------------------------------------
# What a program needs
# --------------------------------------------------------------------------

def required_glibc(path: os.PathLike | str) -> Optional[Version]:
    """Return the newest glibc symbol version the ELF file *path* needs.

    The versions are read from the string table of the file's
    ``.gnu.version_r`` section; the program is not run.

    Returns
    -------
    :
        The version, or None if *path* is not a readable ELF file or needs
        no versioned glibc symbols (scripts, static programs, programs
        linked against another C library).
    """
    try:
        # A folder on the PATH may be written by a box.  A pipe there would
        # make a plain open wait for ever, so: do not wait, and read only a
        # regular file.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None
            strtab = _verneed_strings(fh)
    except (OSError, struct.error, ValueError):
        return None
    found = [(int(a), int(b)) for a, b in _SYMBOL_VERSION_RE.findall(strtab)]
    return max(found) if found else None


def _verneed_strings(fh) -> bytes:
    """Return the string table used by the ``.gnu.version_r`` section of *fh*."""
    ident = fh.read(16)
    if len(ident) < 16 or ident[:4] != b"\x7fELF":
        return b""
    is64 = ident[4] == 2
    end = "<" if ident[5] == 1 else ">"
    if is64:
        header = struct.unpack(end + "HHIQQQIHHHHHH", fh.read(48))
        sec_fmt, idx = end + "IIQQQQIIQQ", (1, 4, 5, 6)
    else:
        header = struct.unpack(end + "HHIIIIIHHHHHH", fh.read(36))
        sec_fmt, idx = end + "IIIIIIIIII", (1, 4, 5, 6)
    shoff, shentsize, shnum = header[5], header[10], header[11]
    if not shoff or not shnum or shentsize < struct.calcsize(sec_fmt):
        return b""
    if shentsize > _MAX_SHENTSIZE or shentsize * shnum > _MAX_SECTION_TABLE:
        return b""      # no real program has such a table; the header is a box's to write
    fh.seek(shoff)
    table = fh.read(shentsize * shnum)
    size = struct.calcsize(sec_fmt)
    sections = [
        struct.unpack_from(sec_fmt, table, i * shentsize)
        for i in range(shnum)
        if i * shentsize + size <= len(table)
    ]
    out = b""
    for sec in sections:
        sh_type, _, _, link = (sec[i] for i in idx)
        if sh_type != _SHT_GNU_VERNEED or link >= len(sections):
            continue
        _, offset, length, _ = (sections[link][i] for i in idx)
        fh.seek(offset)
        out += fh.read(min(length, _MAX_STRTAB - len(out)))
        if len(out) >= _MAX_STRTAB:
            break
    return out


def programs_needing_newer(
    dirs: Iterable[str], available: Version
) -> Tuple[int, List[Tuple[str, Version]]]:
    """Find the programs in *dirs* that need a newer glibc than *available*.

    Parameters
    ----------
    dirs
        Directories to look in (``PATH`` entries); they are not searched
        recursively.
    available
        The glibc version of the image.

    Returns
    -------
    :
        ``(checked, too_new)``: the number of glibc-linked programs looked
        at, and ``(path, needed version)`` for each one that needs more than
        *available*, in the order found.
    """
    checked = 0
    too_new: List[Tuple[str, Version]] = []
    seen = set()
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names[:MAX_PROGRAMS_PER_FOLDER]:
            full = os.path.join(d, name)
            real = os.path.realpath(full)
            if real in seen or not os.path.isfile(real) or not os.access(real, os.X_OK):
                continue
            seen.add(real)
            need = required_glibc(real)
            if need is None:
                continue
            checked += 1
            if need > available:
                too_new.append((full, need))
    return checked, too_new


# --------------------------------------------------------------------------
# What an image has
# --------------------------------------------------------------------------

def cache_file() -> Path:
    """Where image glibc versions are remembered."""
    return cache_dir() / "image-glibc.json"


def _load_cache() -> Dict[str, dict]:
    try:
        data = json.loads(cache_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_cache(data: Dict[str, dict]) -> None:
    try:
        f = cache_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
        os.replace(tmp, f)
    except OSError:
        pass  # the cache only saves a second at the next launch


def probe_command(apptainer: str, image: os.PathLike | str) -> List[str]:
    """Return the command that prints the glibc version of *image*."""
    return [apptainer, "exec", "--userns", "--contain", "--cleanenv", "--no-mount", "bind-paths,hostfs",
            str(image), "getconf", "GNU_LIBC_VERSION"]


def image_glibc(
    image: os.PathLike | str,
    apptainer: Optional[str] = None,
    timeout: float = 120.0,
    env: Optional[Dict[str, str]] = None,
) -> Optional[Version]:
    """Return the glibc version of *image*.

    The answer is cached per image file and reused until the file's size or
    modification time changes.

    Parameters
    ----------
    image
        Path to the ``.sif`` file.
    apptainer
        The apptainer executable used to ask the image.  If None, only the
        cache is consulted and nothing is run.
    timeout
        Seconds to wait for the image to answer.

    Returns
    -------
    :
        The version, or None if it is not known: the image is missing, is
        not glibc-based, did not answer, or is not cached and *apptainer*
        is None.
    """
    real = os.path.realpath(str(image))
    try:
        st = os.stat(real)
    except OSError:
        return None
    stamp = [st.st_size, st.st_mtime_ns]
    cache = _load_cache()
    hit = cache.get(real)
    if isinstance(hit, dict) and hit.get("stamp") == stamp:
        version = hit.get("glibc")
        return (int(version[0]), int(version[1])) if version else None
    if apptainer is None:
        return None
    try:
        res = subprocess.run(
            probe_command(apptainer, real),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            text=True,
            start_new_session=True,   # the image's program gets no terminal of ours
            env=env if env is not None else hostenv.build("box"),
        )
    except (OSError, subprocess.SubprocessError):
        return None  # not cached: the runtime failed, which says nothing about the image
    out = res.stdout.strip()
    version = parse_version(out) if res.returncode == 0 and out.startswith("glibc") else None
    cache = {k: v for k, v in cache.items() if os.path.exists(k[len("programs:"):] if k.startswith("programs:") else k)}
    cache[real] = {"stamp": stamp, "glibc": list(version) if version else None}
    _save_cache(cache)
    return version


def _entries_key(image: os.PathLike | str, path_entries: Sequence[str]) -> Optional[dict]:
    """What a remembered list of programs holds for: the image file and the ``PATH`` folders, as they are now.

    Only ``stat`` is used: no file in a ``PATH`` folder is opened.
    """
    try:
        st = os.stat(os.path.realpath(str(image)))
        return {"image": [st.st_size, st.st_mtime_ns],
                "entries": [[e, os.stat(e).st_mtime_ns] for e in path_entries]}
    except OSError:
        return None


def remember_programs(image: os.PathLike | str, path_entries: Sequence[str],
                      too_new: Sequence[Tuple[str, Version]]) -> None:
    """Keep what `programs_needing_newer` found (``walls doctor``), for the warning at launch."""
    key = _entries_key(image, path_entries)
    if key is None:
        return
    cache = _load_cache()
    cache["programs:" + os.path.realpath(str(image))] = {**key, "too_new": [[p, list(v)] for p, v in too_new[:50]],
                                                         "count": len(too_new)}
    _save_cache(cache)


def remembered_programs(image: os.PathLike | str, path_entries: Sequence[str]) -> Optional[Tuple[int, List[str]]]:
    """What ``walls doctor`` last found for this image and these ``PATH`` folders.

    Returns
    -------
    :
        ``(how many programs need a newer glibc, the first few)``, or None
        if doctor has not run since the image or a ``PATH`` folder changed.
        A launch reads no program files itself: among them can be files a
        box wrote.
    """
    hit = _load_cache().get("programs:" + os.path.realpath(str(image)))
    key = _entries_key(image, path_entries)
    if not isinstance(hit, dict) or key is None or any(hit.get(k) != v for k, v in key.items()):
        return None
    try:
        return int(hit["count"]), [str(p) for p, _ in hit["too_new"][:3]]
    except (KeyError, TypeError, ValueError):
        return None


def launch_warning(host: Optional[Version], image: Optional[Version],
                   known: Optional[Tuple[int, List[str]]] = None) -> Optional[str]:
    """Return a warning if host programs may need a newer glibc than the image has.

    Every program that runs on the host needs at most the host's glibc, so
    there is nothing to warn about unless the host's glibc is the newer one.
    With *known* (`remembered_programs`) the warning says how many programs
    it is about, and there is none when ``walls doctor`` found no such
    program.
    """
    if host is None or image is None or host <= image:
        return None
    if known is not None:
        count, first = known
        if count == 0:
            return None
        return (f"host PATH: {count} host program(s) need a newer glibc than the image's "
                f"{format_version(image)} and will not run in the box (such as {', '.join(first)}; "
                "'walls doctor' lists them)")
    return (
        f"host PATH: this machine has glibc {format_version(host)} but the image has "
        f"{format_version(image)}; host programs built for the newer one will not run in "
        "the box ('walls doctor' lists them)"
    )


def describe(too_new: Sequence[Tuple[str, Version]], image: Version, limit: int = 10) -> str:
    """Summarise the programs that need a newer glibc than the image's."""
    shown = ", ".join(f"{p} (needs {format_version(v)})" for p, v in too_new[:limit])
    more = f" and {len(too_new) - limit} more" if len(too_new) > limit else ""
    return (
        f"host PATH: {len(too_new)} program(s) need a newer glibc than the image's "
        f"{format_version(image)} and will not run in the box: {shown}{more}"
    )
