"""Whether a box can write the git settings that ``walls push`` and ``walls fetch`` run under.

Git on the host reads the user's own settings, and these can name programs:
hooks, the ssh command, credential helpers.  A box that can write a file they
are kept in, or one they include, or a program they name, would have its
program run by ``walls push`` with the user's rights.

The files are followed one at a time, each include whatever its condition,
and none that a box can write is opened: such a file may be empty now and
filled a moment later, and one that is not there yet can be made.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from . import hostenv
from .walled import printable

#: Seconds and output allowed for reading one file, and the most files followed.
TIMEOUT = 10.0
MAX_OUTPUT = 256 * 1024
MAX_FILES = 200

_INCLUDE = r"include\.path|includeif\..*\.path"
#: Settings that name a program, or a folder with hooks, which walls' own git may run.
_PROGRAM = (r"core\.(hookspath|sshcommand|askpass|gitproxy|fsmonitor|alternaterefscommand)|init\.templatedir"
            r"|credential\.(.*\.)?helper|uploadpack\.packobjectshook|gpg\.(.*\.)?program|hook\..*\.command")
_WANTED = f"^({_INCLUDE}|{_PROGRAM})$"
_PATH = re.compile(r"""~?/[^\s'"`;|&<>()]+""")


class Unreadable(Exception):
    """Git could not read one of the files."""


@dataclass(frozen=True)
class Exposed:
    """One file of the settings, or a path a setting names, that a box can write."""

    path: str
    #: The place a box can write that it lies in.
    place: str
    #: The file that includes or names it; empty for a file git reads by itself.
    named_in: str = ""
    #: The setting that names it, when it is not a file with settings.
    setting: str = ""

    @property
    def said(self) -> str:
        """What it is and why it matters, as part of a sentence."""
        what = printable(self.path)
        if self.setting:
            what += f" (named by {printable(self.setting)} in {printable(self.named_in)})"
        elif self.named_in:
            what += f" (included by {printable(self.named_in)})"
        return f"{what} is in or leads into {printable(self.place)}, which a box can write to"


def _ask(git: str, env: Dict[str, str], *args: str) -> Tuple[int, List[str]]:
    """Run ``git config`` outside any repository; the exit code and the parts of its answer."""
    from . import broker  # imported here: only for its bounded run of a program

    try:
        rc, out, _err = broker.run_bounded([git, "--git-dir=/dev/null", "config", "--no-includes", "-z", *args],
                                           env, "/", TIMEOUT, MAX_OUTPUT, new_session=True)
    except OSError as exc:
        raise Unreadable("git could not be started") from exc
    return rc, [part for part in os.fsdecode(out).split("\0") if part]


def _first_files(git: str, env: Dict[str, str]) -> List[str]:
    """The files git reads by itself: the system's, and the two of the user."""
    rc, parts = _ask(git, {k: v for k, v in env.items() if k != "GIT_CONFIG_NOSYSTEM"}, "--system", "--show-origin", "--name-only", "--list")
    system = [p[len("file:"):] for p in parts if p.startswith("file:")] if rc == 0 else []
    home = env.get("HOME") or os.path.expanduser("~")
    base = env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return [*dict.fromkeys(system), os.path.join(base, "git", "config"), os.path.join(home, ".gitconfig")]


def _paths_in(value: str, home: str) -> List[str]:
    """The absolute paths in the value of a setting that names a program."""
    value = os.path.expandvars(value.strip())
    found = _PATH.findall(value)
    if value.startswith(("/", "~/")):
        found.append(value)             # a folder may have a space in its name
    return list(dict.fromkeys(home + p[1:] if p.startswith("~") else p for p in found))


def exposed(git: str, env: Dict[str, str], place: Callable[[str], Optional[str]]) -> List[Exposed]:
    """What of the user's git settings a box can write.

    Parameters
    ----------
    git, env
        The git to ask and the environment walls runs it with.
    place
        Says in which place a box can write a path lies, if any
        (`hostenv.checker`, `walled.writable_place`).

    Raises
    ------
    Unreadable
        If git cannot read a file, or there are too many.
    """
    # git reads the user's settings, includes followed, also when it is asked about one file: not here
    env = {**env, **hostenv.GIT_NO_TRACE, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    home = env.get("HOME") or os.path.expanduser("~")
    todo: List[Tuple[str, str]] = [(path, "") for path in _first_files(git, env)]
    out: List[Exposed] = []
    seen = set()
    while todo:
        path, named_in = todo.pop(0)
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > MAX_FILES:
            raise Unreadable(f"your git settings include more than {MAX_FILES} files")
        where = place(path)
        if where:
            out.append(Exposed(path, where, named_in))
            continue
        if not os.path.isfile(path) or not os.access(path, os.R_OK):
            continue
        rc, parts = _ask(git, env, "--type=path", "--file", path, "--get-regexp", _WANTED)
        if rc not in (0, 1):                    # 1: none of them is set
            raise Unreadable(f"git could not read {printable(path)}")
        for part in parts:
            key, _, value = part.partition("\n")
            if re.fullmatch(_INCLUDE, key, re.S):
                todo.append((os.path.join(os.path.dirname(path), value), path))
                continue
            for named in _paths_in(value, home):
                where = place(named)
                if where:
                    out.append(Exposed(named, where, path, key))
                    break
    return out
