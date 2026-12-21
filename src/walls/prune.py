"""What walls keeps for folders that are gone, or that had no box for a long time, found and deleted.

walls names what it keeps for a walled folder after the folder's real path:
its settings in the configuration file, its box home (Claude Code, its
login and its conversations), its scratch folder and its push clones.
When the folder is deleted all of that stays, and the box homes are large.
This module finds it (`find`) and deletes it (`remove`).

Of a folder that is gone everything is deleted.  Of a folder that is still
there and only went unused (asked for by an age), the box home, the
scratch folder and the push clones are deleted, and its settings and its
entry on the record of walled folders stay: the folder can be walled again
as it was, and the record is what walls' checks rely on.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

from . import config as C
from . import moved as M
from . import walled as W

#: The states of a folder walls keeps something for.
GONE, IDLE, UNSURE = "gone", "idle", "cannot tell"

#: How a folder that `walls moved --replace` put aside is named.
_ASIDE = re.compile(r"\.before-move-\d{8}-\d{6}\Z")


@dataclass
class Item:
    """One thing walls keeps for a folder."""

    #: What it is, as it is said to a person.
    what: str
    #: ``home``, ``work``, ``push``, ``settings`` or ``record``.
    kind: str
    #: The folder that holds it; None for settings and the record.
    path: Optional[Path] = None
    #: Its size in bytes, for a folder.
    size: int = 0
    #: For a push clone: how many commits it holds that were never pushed; None when that cannot be told.
    unpushed: Optional[int] = 0


@dataclass
class Kept:
    """A folder and what walls keeps for it."""

    #: The real path the folder had; empty for what `walls moved --replace` put aside.
    key: str
    #: `GONE`, `IDLE` or `UNSURE`.
    state: str
    #: When something of it was last written, in seconds since 1970; None when nothing tells.
    last: Optional[float] = None
    items: List[Item] = field(default_factory=list)
    #: Why nothing of it is deleted, when that is so.
    held: str = ""

    @property
    def size(self) -> int:
        """The bytes of all its folders."""
        return sum(item.size for item in self.items)


def age(text: str) -> float:
    """The seconds of an age as it is typed: ``30d``, ``6w``, ``1y``, or a number of days.

    Raises
    ------
    ValueError
        If *text* is none of these.
    """
    found = re.fullmatch(r"(\d+)\s*([dwy]?)", text.strip().lower())
    if not found:
        raise ValueError(f"'{text}' is not an age: write a number of days, or one with d, w or y (30d, 6w, 1y)")
    return int(found.group(1)) * {"": 1, "d": 1, "w": 7, "y": 365}[found.group(2)] * 86400.0


def state_of(key: str) -> Optional[str]:
    """`GONE` or `UNSURE` for the folder that was at *key*; None when it is there.

    A folder is taken for gone only when the folder it lay in can be told
    from a disk that is not mounted here: when the nearest folder above it
    that exists is empty, or is ``/``, or cannot be read, it is `UNSURE`.
    """
    try:
        os.stat(key)
        return None
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        return UNSURE
    above = os.path.dirname(key)
    while above != "/" and not os.path.isdir(above):
        above = os.path.dirname(above)
    try:
        if above == "/" or not os.listdir(above):
            return UNSURE
    except OSError:
        return UNSURE
    return GONE


def size_of(path: Path) -> int:
    """The bytes of the files under *path*; links are counted as links, not followed."""
    total = 0
    for folder, _dirs, files in os.walk(path, onerror=lambda exc: None):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def _last(path: Path) -> Optional[float]:
    """When *path*, something right in it or something right in its ``.claude`` was last written."""
    times: List[float] = []
    for folder in (path, path / ".claude", path / ".claude" / "projects"):
        try:
            times.append(os.lstat(folder).st_mtime)
            for name in os.listdir(folder):
                try:
                    times.append(os.lstat(folder / name).st_mtime)
                except OSError:
                    pass
        except OSError:
            continue
    return max(times) if times else None


def _unpushed(clone: Path) -> Optional[int]:
    """How many commits the push clone *clone* took from the walled folder that its remote does not have."""
    from . import push as P

    try:
        proc = P._git(clone, "rev-list", "--count", f"--glob={P.FETCHED}", f"--glob={P.FETCHED_ALL}heads/",
                      "--not", "--remotes=origin", check=False, quiet=True)
        return int(proc.stdout.strip()) if proc.returncode == 0 else None
    except (P.PushError, ValueError, OSError):
        return None


def _own(path: Path, root: Path) -> bool:
    """Whether *path* is a folder of its own right in *root*, and no link: only such a one is ever deleted."""
    return (not os.path.islink(path) and path.is_dir()
            and os.path.realpath(path) == os.path.join(os.path.realpath(root), path.name))


def items_of(key: str, raw: C.Config, everything: bool) -> List[Item]:
    """What walls keeps for the folder with the key *key*.

    Parameters
    ----------
    key
        The real path the folder has or had.
    raw
        The configuration as it is in the file.
    everything
        Also its settings and its entry on the record (for a folder that is gone).
    """
    from . import push as P

    found: List[Item] = []
    homes = C.walls_home() / "homes"
    home = homes / W.scratch_name(key)
    if _own(home, homes):
        found.append(Item("box home (Claude Code, its login and its conversations there)", "home", home))
    works = C.expand(C.effective(raw, key)["paths"]["work"])
    work = works / W.scratch_name(key)
    if _own(work, works):
        found.append(Item("scratch folder", "work", work))
    main = P.clone_path_of(key)
    if _own(main, P.push_root()):
        found.append(Item("push clone", "push", main, unpushed=_unpushed(main)))
        for path in P.submodules_set_up(main):
            clone = P.submodule_clone_path_of(key, path)
            if _own(clone, clone.parent):
                found.append(Item(f"push clone of the submodule {path}", "push", clone, unpushed=_unpushed(clone)))
    for item in found:
        item.size = size_of(item.path) if item.path else 0
    if everything:
        table = raw.get("folders", {})
        if isinstance(table, dict) and key in table:
            found.append(Item("settings and permissions in the configuration file", "settings"))
        if any(entry.path == key and entry.kind == "folder" for entry in W.entries()):
            found.append(Item("entry on the record of walled folders", "record"))
    return found


def put_aside() -> List[Item]:
    """The folders that `walls moved --replace` put aside: box homes, scratch folders and push clones."""
    from . import push as P

    found: List[Item] = []
    roots = [(C.walls_home() / "homes", "home", "box home"),
             (C.expand(C.effective(C.load_raw())["paths"]["work"]), "work", "scratch folder"),
             (P.push_root(), "push", "push clone")]
    for root, kind, what in roots:
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if _ASIDE.search(name) and _own(root / name, root):
                found.append(Item(f"{what} put aside by 'walls moved --replace'", kind, root / name,
                                  size_of(root / name), _unpushed(root / name) if kind == "push" else 0))
    return found


def find(raw: C.Config, older_than: Optional[float] = None, only: Optional[Sequence[str]] = None,
         now: Optional[float] = None) -> List[Kept]:
    """The folders walls keeps something for that is no longer of use.

    Parameters
    ----------
    raw
        The configuration as it is in the file.
    older_than
        Seconds. With it, a folder that is still there is found too, when
        nothing of what walls keeps for it was written for that long.
        Without it, only folders that are gone.
    only
        Keys: only these folders are looked at.
    now
        The time to count from (default: now).

    Returns
    -------
    :
        One entry for each folder, by path; those of which walls cannot
        tell whether they are gone are among them, with nothing to delete.
    """
    now = time.time() if now is None else now
    found: List[Kept] = []
    for key in M.known(raw):
        if only is not None and key not in only:
            continue
        state = state_of(key)
        if state is None and older_than is None:
            continue
        items = items_of(key, raw, everything=state == GONE)
        times = [t for t in (_last(item.path) for item in items if item.path) if t is not None]
        last = max(times) if times else None
        if state is None:
            if last is None or now - last < older_than or not items:      # type: ignore[operator]
                continue
            state = IDLE
        elif state == GONE and older_than is not None and last is not None and now - last < older_than:
            continue
        if state == UNSURE:
            found.append(Kept(key, state, last, [], "the folder it lay in is not there either, or is empty: "
                                                    "its disk may not be mounted on this machine"))
        elif items:
            found.append(Kept(key, state, last, items))
    return found


def remove(kept: Kept, raw: C.Config, unpushed: bool = False) -> List[str]:
    """Delete what *kept* lists; what was done, line by line.

    Parameters
    ----------
    kept
        A folder as `find` gave it.
    raw
        The configuration as it is in the file; it is changed and written
        when the folder's settings are deleted.
    unpushed
        Whether a push clone with commits that were never pushed is deleted
        too.  Of a folder that is gone they may be the only copy.

    Raises
    ------
    OSError
        If a folder cannot be deleted.  What was done before stays done.
    """
    done: List[str] = []
    stays = False
    for item in kept.items:
        if item.path is not None:
            if item.kind == "push" and kept.state != IDLE and item.unpushed != 0 and not unpushed:
                done.append(f"kept, it holds commits that were never pushed: {item.path}")
                stays = True
                continue
            if not _own(item.path, item.path.parent):
                done.append(f"left alone, it is no longer a folder of its own: {item.path}")
                continue
            shutil.rmtree(item.path)
            if item.kind == "home":
                try:
                    W.drop(item.path)
                except OSError:
                    pass
            done.append(f"deleted the {item.what.split(' (')[0]}: {item.path}")
        elif item.kind == "settings":
            table = raw.get("folders", {})
            if isinstance(table, dict) and kept.key in table:
                del table[kept.key]
                C.save_raw(raw)
                done.append(f"deleted its settings in {C.config_path()}")
        elif item.kind == "record" and stays:
            done.append("it stays on the record of walled folders, so that what was kept is found again")
        elif item.kind == "record":
            W.drop(kept.key)
            done.append("took it off the record of walled folders")
    return done
