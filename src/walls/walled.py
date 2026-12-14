"""The record of what boxes can write.

A check that knows only the launch at hand can be got round from another
walled folder: all boxes of a user share one box home, so the agent of one
folder runs code in the boxes of the others, and what it prepares in its own
folder (a link, a planted program) is met by a later launch elsewhere.  So
walls remembers every folder it has walled and every read-write mount it has
given, and the checks ask this record.

The record is a folder in ``WALLS_HOME`` (which no box can reach) with one
small file per entry, named by a hash of the path and made exclusively:
launches at the same time, also on different hosts over a shared home, lose
nothing.  An entry that was dropped by hand leaves a marker, so that seeding
does not bring it back.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import expand, walls_home

#: What an entry is: a walled folder, a read-write mount, a box home folder or
#: a root of the boxes' scratch folders.
KINDS = ("folder", "rw", "home", "work")

#: Name of the file that says seeding has been done (see `seed`).
_SEEDED = "seeded-1"

#: Most links followed when a path is resolved step by step.
_MAX_LINKS = 40


@dataclass(frozen=True)
class Entry:
    """One recorded place: its real path and what it was (see `KINDS`)."""

    path: str
    kind: str


def printable(text: str) -> str:
    """*text* with everything a terminal could act on replaced by ``?``.

    Paths in the record were made by boxes, or lie where boxes write.
    """
    return "".join(c if c.isprintable() else "?" for c in text)


def record_dir() -> Path:
    """The folder that holds the record."""
    return walls_home() / "walled"


def scratch_name(folder: os.PathLike | str) -> str:
    """The name of the scratch folder of a walled *folder* (a real path).

    It carries a short hash of the full path, so that two folders with the
    same last part never share scratch space.  The hash also lets a path be
    tested against the scratch folders that exist: see `learn`.
    """
    folder = str(folder)
    display = os.path.basename(folder) or "root"
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", display)
    return f"{safe}-{hashlib.sha1(folder.encode()).hexdigest()[:8]}"


def _file(path: str) -> Path:
    return record_dir() / hashlib.sha1(path.encode()).hexdigest()[:20]


def _marker(path: str) -> Path:
    return _file(path).with_suffix(".dropped")


def add(path: os.PathLike | str, kind: str, again: bool = False) -> bool:
    """Record the real path of *path* as a place a box can write.

    Parameters
    ----------
    path
        The folder.  Its real path is recorded.
    kind
        One of `KINDS`.
    again
        True at a launch: the place is in use, so a marker left by `drop` is
        removed.  False for what seeding finds: a dropped entry stays dropped.

    Returns
    -------
    :
        True if the entry is in the record afterwards.

    Raises
    ------
    OSError
        If the record cannot be written.
    """
    real = os.path.realpath(str(path))
    marker = _marker(real)
    if marker.exists():
        if not again:
            return False
        marker.unlink()
    target = _file(real)
    record_dir().mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return True
    with os.fdopen(fd, "w") as fh:
        json.dump({"path": real, "kind": kind}, fh)
    return True


def drop(path: os.PathLike | str) -> bool:
    """Take *path* out of the record and leave a marker so that it stays out.

    Returns
    -------
    :
        True if it was in the record.
    """
    real = os.path.realpath(str(path))
    record_dir().mkdir(parents=True, exist_ok=True)
    known = _file(real).exists()
    _marker(real).write_text(json.dumps({"path": real}))
    if known:
        _file(real).unlink()
    return known


def entries() -> List[Entry]:
    """Everything in the record, sorted by path.  Unreadable files are passed over."""
    found: List[Entry] = []
    try:
        names = os.listdir(record_dir())
    except OSError:
        return found
    for name in names:
        if "." in name or name == _SEEDED:
            continue
        try:
            data = json.loads((record_dir() / name).read_text())
            found.append(Entry(str(data["path"]), str(data.get("kind", "folder"))))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(found, key=lambda e: e.path)


# --------------------------------------------------------------------------
# Seeding: what was walled before the record existed
# --------------------------------------------------------------------------

def _rw_binds(argv: Sequence[Any]) -> List[str]:
    """The sources of the read-write binds in a stored Apptainer command."""
    out: List[str] = []
    for flag, value in zip(argv, argv[1:]):
        if flag == "--bind" and isinstance(value, str) and value.endswith(":rw"):
            source = value[:-3].split(":", 1)[0]
            if source.startswith("/"):
                out.append(source)
    return out


def _seed_sources(raw: Dict[str, Any]) -> Iterable[tuple]:
    """Yield ``(path, kind)`` for every place the files on disk still name."""
    for path in raw.get("mounts", {}).get("rw", []) or []:
        yield path, "rw"
    for folder, table in (raw.get("folders", {}) or {}).items():
        yield folder, "folder"
        for path in (table.get("mounts", {}) or {}).get("rw", []) or []:
            yield path, "rw"
    ledger = walls_home() / "slurm"
    try:
        jobs = sorted(os.listdir(ledger / "jobs"))
    except OSError:
        jobs = []
    for job in jobs:
        try:
            spec = json.loads((ledger / "jobs" / job / "spec.json").read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(spec, dict):
            continue
        if spec.get("box_folder"):
            yield str(spec["box_folder"]), "folder"
        argv = spec.get("argv")
        if isinstance(argv, list):
            for path in _rw_binds(argv):
                yield path, "rw"
    try:
        counted = json.loads((ledger / "submissions.json").read_text()).get("folders", {})
    except (OSError, ValueError, AttributeError):
        counted = {}
    for folder in counted if isinstance(counted, dict) else {}:
        yield str(folder), "folder"
    # each push clone names the walled repository it was set up for
    try:
        clones = os.listdir(walls_home() / "push")
    except OSError:
        clones = []
    for clone in clones:
        try:
            text = (walls_home() / "push" / clone / "config").read_text()
        except OSError:
            continue
        section = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("["):
                section = line.strip("[]").strip().lower()
            elif section == "walls" and line.lower().startswith("source"):
                value = line.split("=", 1)[1].strip() if "=" in line else ""
                if value.startswith("/"):
                    yield value, "folder"
    # the folders of walls before everything moved into ~/.walls
    for legacy, kind in (("~/claude-home", "home"), ("~/claude-work", "work")):
        if os.path.isdir(os.path.expanduser(legacy)):
            yield os.path.expanduser(legacy), kind


def seed(raw: Dict[str, Any]) -> int:
    """Fill the record, once, from what earlier versions left on disk.

    The sources are the folders and read-write mounts in the configuration
    *raw*, the Slurm ledger (the folder each job was submitted from, the
    read-write mounts of its stored command, the folders in the daily
    count), the push clones, and the home and scratch folders of walls
    before ``~/.walls``.  What is found is written to the record, so that it
    stays known when its source is pruned.  A walled folder that left only a
    scratch folder is found later, by `learn`.

    Returns
    -------
    :
        The number of entries added; 0 if seeding was done before.

    Raises
    ------
    OSError
        If the record cannot be written.
    """
    done = record_dir() / _SEEDED
    if done.exists():
        return 0
    record_dir().mkdir(parents=True, exist_ok=True)
    before = {e.path for e in entries()}
    for path, kind in _seed_sources(raw):
        if isinstance(path, str) and path.startswith("/"):
            add(path, kind)
    done.write_text("")
    return len({e.path for e in entries()} - before)


def learn(path: os.PathLike | str, work_roots: Sequence[os.PathLike | str]) -> Optional[str]:
    """Find out from the scratch folders whether *path* is in a walled folder.

    Every walled folder has a scratch folder named after a hash of its real
    path (`scratch_name`).  The names cannot be turned back into paths, but
    a path can be tested: *path* and each folder above it is hashed and
    looked up among the scratch folders in *work_roots*.  A folder found
    this way is added to the record.

    Returns
    -------
    :
        The walled folder that holds *path*, or None.
    """
    names: set = set()
    for root in work_roots:
        try:
            names.update(os.listdir(root))
        except OSError:
            continue
    if not names:
        return None
    here = os.path.abspath(str(path))
    found: Optional[str] = None
    while True:
        if scratch_name(here) in names and not _marker(here).exists():
            try:
                add(here, "folder")
            except OSError:
                pass
            found = here          # keep going: the outermost one is wanted
        parent = os.path.dirname(here)
        if parent == here:
            return found
        here = parent


# --------------------------------------------------------------------------
# Asking the record
# --------------------------------------------------------------------------

def is_within(path: str, folder: str) -> bool:
    """True if *path* is *folder* or lies below it (both absolute, compared as text)."""
    folder = folder.rstrip("/") or "/"
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def steps(path: os.PathLike | str) -> List[str]:
    """Every path met while *path* is resolved: as given, after each link, and the real path.

    Looking only at the two ends misses a link outside every place a box can
    write that leads into a walled folder, where a box then turns the next
    part into a link leading out again.
    """
    current = os.path.abspath(os.path.expanduser(str(path)))
    out = [current]
    for _ in range(_MAX_LINKS):
        parts = Path(current).parts
        prefix = parts[0]
        for i, part in enumerate(parts[1:], 1):
            prefix = os.path.join(prefix, part)
            if os.path.islink(prefix):
                try:
                    target = os.readlink(prefix)
                except OSError:
                    continue
                current = os.path.normpath(
                    os.path.join(os.path.dirname(prefix), target, *parts[i + 1:]))
                out.append(current)
                break
        else:
            break
    out.append(os.path.realpath(str(path)))
    return list(dict.fromkeys(out))


def places(cfg: Dict[str, Any], also: Sequence[os.PathLike | str] = ()) -> List[str]:
    """Every place a box can write, as real paths.

    These are the entries of the record, the box home and the scratch root
    of the configuration *cfg*, and whatever *also* names (the walled folder
    and read-write mounts of a launch that is being built and is not in the
    record yet).  The folder that holds the homes of single folders and the
    built-in shared home count whole, whether or not a box has used them:
    *cfg* names the home of one folder only.
    """
    out = [e.path for e in entries()]
    out += [os.path.realpath(expand(cfg["paths"]["home"])),
            os.path.realpath(expand(cfg["paths"]["work"])),
            os.path.realpath(walls_home() / "homes"), os.path.realpath(walls_home() / "home")]
    out += [os.path.realpath(str(p)) for p in also]
    return list(dict.fromkeys(out))


def work_roots(cfg: Dict[str, Any]) -> List[str]:
    """The scratch roots that exist: the configured one and every recorded one."""
    roots = [os.path.realpath(expand(cfg["paths"]["work"]))]
    roots += [e.path for e in entries() if e.kind == "work"]
    return list(dict.fromkeys(roots))


def writable_place(path: os.PathLike | str, cfg: Dict[str, Any],
                   also: Sequence[os.PathLike | str] = ()) -> Optional[str]:
    """The place a box can write that *path* is in, or None.

    A path is in such a place when the path as given, any path met while
    its links are followed one at a time, or its real path is in one (see
    `steps`).  Folders known only through their scratch folder are found on
    the way (see `learn`).
    """
    known = places(cfg, also)
    roots = work_roots(cfg)
    for form in steps(path):
        for place in known:
            if is_within(form, place):
                return place
        found = learn(form, roots)
        if found:
            return found
    return None


# --------------------------------------------------------------------------
# Rules for what may be mounted
# --------------------------------------------------------------------------

#: Characters that change the meaning of a path handed to Apptainer:
#: ``--bind`` is split at ``,`` and ``:`` and reads ``\`` as an escape.
BIND_UNSAFE = ',:\\"'

#: Folders that are never mounted, nor anything in or around them: who can
#: reach the munge socket or Slurm's own folders talks to Slurm past walls.
#: ``WALLS_HOME`` is added by `forbidden`.
NEVER_MOUNTED = ("/run/munge", "/run/slurm", "/run/slurmctld", "/run/slurmdbd")


def bad_character(path: os.PathLike | str) -> Optional[str]:
    """Name the first character of *path* that walls does not hand to Apptainer.

    Returns
    -------
    :
        A description such as ``"a comma"``, or None if the path is plain.
    """
    names = {",": "a comma", ":": "a colon", "\\": "a backslash", '"': "a double quote"}
    for ch in str(path):
        if ch in names:
            return names[ch]
        if not ch.isprintable():
            return "a control character" if ord(ch) < 32 or ord(ch) == 127 else "an unprintable character"
    return None


def forbidden(path: os.PathLike | str) -> Optional[str]:
    """The folder of `NEVER_MOUNTED` or ``WALLS_HOME`` that *path* is, is in, or contains."""
    real = os.path.realpath(str(path))
    for place in (*NEVER_MOUNTED, os.path.realpath(walls_home())):
        if is_within(real, place) or is_within(place, real):
            return place
    return None


def _outermost(form: str, known: Sequence[str], roots: Sequence[str]) -> Optional[str]:
    """The outermost place a box can write that holds *form*, or None."""
    found = [p for p in known if is_within(form, p)]
    learned = learn(form, roots)
    if learned:
        found.append(learned)
    return min(found, key=len) if found else None


def leaves_its_place(path: os.PathLike | str, cfg: Dict[str, Any],
                     also: Sequence[os.PathLike | str] = ()) -> Optional[str]:
    """Say whether resolving *path* leads out of a place a box can write.

    This is the rule for a host ``PATH`` entry.  A box can turn any part of
    a path in its folder into a link, and the entry would then be mounted
    wherever the link leads (``env/bin`` linked to ``~/.ssh``).  So from the
    first step of resolving that lies in a place a box can write, every
    later step and the result must stay inside the outermost such place
    around it.  Links before that, such as the user's own ``~/X`` to a
    project folder, are followed.

    Returns
    -------
    :
        None if the path may be followed; otherwise the place it leaves.
    """
    known = places(cfg, also)
    roots = work_roots(cfg)
    forms = steps(path)
    for i, form in enumerate(forms):
        place = _outermost(form, known, roots)
        if place is None:
            continue
        for later in forms[i + 1:]:
            if not is_within(later, place):
                return place
        return None
    return None


def through_link(path: os.PathLike | str, cfg: Dict[str, Any],
                 also: Sequence[os.PathLike | str] = ()) -> Optional[str]:
    """The place a box can write in which *path* passes through a link, or None.

    This is the rule for a mount the user asks for and for the walled
    folder: the path may go through links of the user's own, but once it is
    in a place a box can write it must be real from there on.  A box could
    have made the link, and the target would be mounted (read-write, for
    ``--rw``).
    """
    known = places(cfg, also)
    roots = work_roots(cfg)
    forms = steps(path)
    for form in forms[:-1]:          # every form but the real path still has a link in it
        place = _outermost(form, known, roots)
        if place is not None:
            return place
    return None
