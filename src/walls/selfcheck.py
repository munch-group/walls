"""walls does not run from a place a box can write.

walls is what keeps a box in; if a box can change the Python that runs
walls, the walls package or anything else on Python's module path, the next
start of walls on the host runs the box's code outside any box.  Typical
case: walls installed in a project's own environment, and that project
walled.

Two checks:

* `at_start`, when the command starts and before anything outside Python's
  standard library is imported: the current folder must not be on the
  module path.  ``python -m walls`` puts it there, and the current folder is
  the one about to be walled.  This module therefore imports nothing but
  the standard library at the top.
* `install_problem`, before every box: the Python, the script, the
  environment, the package and every module path entry must lie outside
  every place a box can write.

What neither can close: a module planted under the name of one of the
standard library's, found before this code runs.  Start walls as ``walls``
(an installed command), not as ``python -m walls`` in a folder a box has
written to.

The setting ``install.allow_writable`` switches both off, for developing
walls itself: for all folders, or for the folder walls is started in.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

try:
    #: The folder walls was started in: relative module path entries mean this one.
    START_DIR: Optional[str] = os.path.realpath(os.getcwd())
except OSError:  # pragma: no cover - the folder is gone
    START_DIR = None

#: False only in walls' own unit tests, which run from the repository.
ENFORCED = True

#: How to install walls for all of a person's folders.
INSTALL = "pixi global install -c conda-forge -c munch-group walls"

HINT = ("Install walls outside the folders you wall (pixi global, conda, or pip install --user). "
        "To run it from here all the same, as when developing walls itself: "
        "'walls config set install.allow_writable true'" + " (for boxes of this folder; with --global for all folders).")


def _allowed() -> bool:
    """Whether ``install.allow_writable`` is true in the configuration.

    Read with the standard library alone (no TOML reader is imported this
    early): the section ``[install]`` is searched for the key, and the
    section of the folder walls was started in (``[folders."DIR".install]``,
    as walls writes it).
    """
    import json

    def of_start_dir(section: str) -> bool:
        if START_DIR is None or not (section.startswith("folders.") and section.endswith(".install")):
            return False
        name = section[len("folders."):-len(".install")]
        try:
            if name[:1] == '"':
                name = json.loads(name)           # a basic string of TOML reads as one of JSON here
            elif name[:1] == "'":
                name = name[1:-1]
        except ValueError:
            return False
        return name == START_DIR

    home = os.environ.get("WALLS_HOME") or os.path.join(os.path.expanduser("~"), ".walls")
    try:
        with open(os.path.join(home, "config.toml"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return False
    section = ""
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("["):
            section = line.strip("[] \t")
        elif (section == "install" or of_start_dir(section)) and re.fullmatch(r"allow_writable\s*=\s*true", line):
            return True
    return False


def module_path() -> List[str]:
    """Python's module path as absolute paths (relative entries from the starting folder)."""
    out: List[str] = []
    for entry in sys.path:
        if not isinstance(entry, str):
            continue
        if not os.path.isabs(entry):
            if START_DIR is None:
                continue
            entry = os.path.normpath(os.path.join(START_DIR, entry))
        out.append(entry)
    return list(dict.fromkeys(out))


def _is_walls_program() -> bool:
    """True when this process was started as the walls command (not, say, as a test run)."""
    if not sys.argv or not sys.argv[0]:
        return False
    started = sys.argv[0]
    main = os.path.join(os.path.dirname(os.path.abspath(__file__)), "__main__.py")
    return os.path.basename(started) == "walls" or os.path.realpath(started) == os.path.realpath(main)


def at_start() -> None:
    """Refuse to go on when the current folder is on Python's module path.

    Called when the command line module is imported, before ``click`` and
    the rest: a module of that name planted in the current folder would be
    imported next.
    """
    if not ENFORCED or START_DIR is None or not _is_walls_program():
        return
    if not any(os.path.realpath(entry) == START_DIR for entry in module_path()):
        return
    if _allowed():
        return
    sys.stderr.write(
        f"Error: the current folder ({START_DIR}) is on Python's module path, so Python would load "
        "modules from it before its own. That is the folder walls is about to wall: a box could "
        "have planted a module there. Start walls as 'walls'"
        + (", or with 'python -P -m walls'. " if sys.version_info >= (3, 11) else ". ") + HINT + "\n")
    sys.exit(2)


def parts_of_the_installation() -> List[Tuple[str, str]]:
    """Everything a start of walls runs or loads code from, as ``(what, path)``."""
    package = os.path.dirname(os.path.abspath(__file__))
    found: List[Tuple[str, str]] = [
        ("the Python that runs walls", os.path.abspath(sys.executable or "")),
        ("the Python that runs walls", os.path.realpath(sys.executable or "")),
        ("Python's environment (sys.prefix)", sys.prefix),
        ("Python's installation (sys.base_prefix)", sys.base_prefix),
        ("the walls package", package),
    ]
    if sys.argv and sys.argv[0] and os.path.exists(sys.argv[0]):
        found.append(("the walls command", os.path.abspath(sys.argv[0])))
    found += [("the module path entry", entry) for entry in module_path()]
    return [(what, path) for what, path in dict.fromkeys(found) if path]


def installed_in(place: Callable[[str], Optional[str]]) -> Optional[str]:
    """The place a box can write that walls is installed in, or None (*place* as for `install_problem`)."""
    if not ENFORCED:
        return None
    return next((where for _what, path in parts_of_the_installation() for where in [place(path)] if where), None)


def install_problem(place: Callable[[str], Optional[str]], read_write: Sequence[str] = (),
                    allow: bool = False, parts: Optional[Iterable[Tuple[str, str]]] = None) -> Optional[str]:
    """Why walls must not start a box from this installation, or None.

    Parameters
    ----------
    place
        Says in which place a box can write a path lies, if any (see
        `walls.hostenv.checker`); every step of resolving the path counts.
    read_write
        The read-write mounts of the launch: none may lie inside a part of
        the installation.
    allow
        The setting ``install.allow_writable``.
    parts
        What to check (default: `parts_of_the_installation`).
    """
    if allow or not ENFORCED:
        return None
    for what, path in (parts_of_the_installation() if parts is None else parts):
        where = place(path)
        if where:
            return (f"{what} ({path}) is in {where}, a folder a box can write to. A box could change "
                    f"what walls itself runs, outside any box. {HINT}")
        if os.path.isdir(path):
            for mount in read_write:
                if mount == path or mount.startswith(path.rstrip("/") + "/"):
                    return (f"the read-write mount {mount} is inside {what} ({path}): a box could change "
                            f"what walls itself runs. {HINT}")
    return None
