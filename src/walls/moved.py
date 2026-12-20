"""What walls keeps about a walled folder by its path, carried over when the folder was moved or renamed.

walls names what it keeps for a folder after the folder's real path: its
permissions in the configuration file, its box home (Claude Code, its
login and its conversations), its push clones and its scratch folder.  A
folder that is moved is a new folder to walls, with none of these.  This
module finds what belongs to the old path and gives it the names of the
new one.  Nothing is deleted: what is in the way at the new names is put
aside under another name, and only when that was asked for.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config as C
from . import walled as W


@dataclass
class Move:
    """One folder of walls' own that gets a new name."""

    #: What it is, as it is said to a person.
    what: str
    src: Path
    dst: Path
    #: ``home``, ``work``, ``push`` or ``projects`` (Claude Code's conversations of the folder, in a box home).
    kind: str
    #: For ``push``: the key of the walled folder the clone belongs to afterwards.
    key: str = ""


@dataclass
class Plan:
    """What carrying a folder over takes."""

    #: Old key and new key of the folder and of each walled folder inside it.
    keys: Dict[str, str] = field(default_factory=dict)
    #: The old keys that have settings of their own.
    settings: List[str] = field(default_factory=list)
    moves: List[Move] = field(default_factory=list)
    #: What is at the new names already, as it is said to a person.
    in_the_way: List[str] = field(default_factory=list)


def known(raw: C.Config) -> List[str]:
    """The keys of the folders walls keeps something for: with settings of their own, or on the record as walled."""
    table = raw.get("folders", {})
    keys = set(table if isinstance(table, dict) else ())
    keys.update(entry.path for entry in W.entries() if entry.kind == "folder")
    return sorted(keys)


def kept(key: str, raw: C.Config) -> List[str]:
    """What walls keeps for the folder with the key *key*, in a few words each."""
    from . import push as P

    found = []
    if key in raw.get("folders", {}):
        found.append("settings")
    if (C.walls_home() / "homes" / W.scratch_name(key)).is_dir():
        found.append("a box home")
    if P.clone_path_of(key).is_dir():
        found.append("a push clone")
    return found


def old_key(typed: str, raw: C.Config) -> Optional[str]:
    """The key walls has for the folder that was at *typed*, or None when it knows no such folder.

    The folder is gone, so its real path cannot be asked for: the path as
    typed is tried, and the real path of its parent with its last part.
    """
    plain = os.path.abspath(os.path.expanduser(typed))
    tries = [plain, os.path.join(os.path.realpath(os.path.dirname(plain)), os.path.basename(plain))]
    keys = known(raw)
    for candidate in tries:
        if candidate in keys or any(k.startswith(candidate + os.sep) for k in keys):
            return candidate
    return None


def projects_name(key: str) -> str:
    """The name of the folder Claude Code keeps the conversations of the folder *key* in, under ``.claude/projects``."""
    return re.sub(r"[^A-Za-z0-9]", "-", key)


def plan(old: str, new: str, raw: C.Config) -> Plan:
    """Work out what carrying the folder with the key *old* over to the key *new* takes.

    Walled folders inside the old one are carried over with it, each to
    the same place inside the new one.
    """
    from . import push as P

    made = Plan()
    table = raw.get("folders", {}) if isinstance(raw.get("folders"), dict) else {}
    for key in known(raw):
        if key == old or key.startswith(old + os.sep):
            made.keys[key] = new + key[len(old):]
    for key, to in made.keys.items():
        if key in table:
            made.settings.append(key)
            if to in table:
                made.in_the_way.append(f"settings for {to} (they would be replaced by those of {key})")
        cfg = C.effective(raw, key)
        homes = C.walls_home() / "homes"
        moves = [Move("box home", homes / W.scratch_name(key), homes / W.scratch_name(to), "home"),
                 Move("scratch folder", C.expand(cfg["paths"]["work"]) / W.scratch_name(key),
                      C.expand(cfg["paths"]["work"]) / W.scratch_name(to), "work")]
        main = P.clone_path_of(key)
        if main.is_dir():
            moves.append(Move("push clone", main, P.clone_path_of(to), "push", to))
            for path in P.submodules_set_up(main):
                moves.append(Move(f"push clone of the submodule {path}", P.submodule_clone_path_of(key, path),
                                  P.submodule_clone_path_of(to, path), "push", to))
        # Claude Code keeps conversations by the path of the folder: in the folder's own home, or in the shared one
        own = moves[0].src.is_dir()
        inside = (moves[0].dst if own else C.expand(cfg["paths"]["home"])) / ".claude" / "projects"
        was = (moves[0].src if own else C.expand(cfg["paths"]["home"])) / ".claude" / "projects" / projects_name(key)
        if was.is_dir():
            moves.append(Move("Claude's conversations of the folder", inside / projects_name(key),
                              inside / projects_name(to), "projects"))
        for move in moves:
            there = move.src.is_dir() or (move.kind == "projects" and was.is_dir())
            if not there or os.path.islink(move.src):
                continue
            made.moves.append(move)
            if os.path.lexists(move.dst) and move.kind != "projects":
                made.in_the_way.append(f"{move.dst} (a {move.what} that is there already)")
    return made


def carry_out(made: Plan, raw: C.Config, replace: bool) -> List[str]:
    """Do what *made* says; what was done, line by line.

    Parameters
    ----------
    made
        The plan.
    raw
        The configuration as it is in the file; it is changed and written.
    replace
        Whether what is in the way may be put aside (folders, under a name
        that ends in ``.before-move-`` and the time) or replaced (settings).

    Raises
    ------
    OSError
        If a folder cannot be given its new name.  What was done before
        stays done.
    """
    from . import push as P

    done: List[str] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if made.settings:
        table: Dict[str, Any] = raw["folders"]
        for key in made.settings:
            table[made.keys[key]] = table.pop(key)
        C.save_raw(raw)
        done.append(f"settings: {len(made.settings)} folder(s) in {C.config_path()}")
    for to in made.keys.values():
        if os.path.isdir(to):
            W.add(to, "folder", again=True)
    for move in made.moves:
        if os.path.lexists(move.dst):
            if move.kind == "projects" or not replace:
                done.append(f"left where it is, {move.dst} is there already: {move.src}")
                continue
            aside = move.dst.with_name(f"{move.dst.name}.before-move-{stamp}")
            os.rename(move.dst, aside)
            done.append(f"put aside: {move.dst} is now {aside}")
        os.rename(move.src, move.dst)
        if move.kind == "push":
            P.set_source(move.dst, move.key)
        done.append(f"{move.what}: {move.dst}")
    return done
