"""Every screen of ``walls permissions`` as a terminal shows it, compared with a stored picture.

The pictures are in ``menu_screens.txt`` beside this file.  A change of the
menu's layout shows as a difference there: run the test with
``WALLS_UPDATE_SCREENS=1`` to write the file anew, and read its diff.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ptymenu as T  # noqa: E402
from ptymenu import DOWN, ENTER, LEFT, RIGHT, UP  # noqa: E402

STORED = Path(__file__).with_name("menu_screens.txt")
#: The walled folder of the pictures, in place of the test's own: as long, so that text is folded alike.
FOLDER = "/home/you/" + "work" * 9 + "/proj"
KEYS = "Enter: back to the menu"


def pictures(tmp_path: Path) -> Dict[str, str]:
    """Walk through the menu and take a picture of each screen."""
    home = tmp_path / "home"
    home.mkdir()
    # pytest's own folder has too long a name to stay on one line of a screen: a short one, always as long
    base = os.path.realpath(tempfile.gettempdir())
    pad = len(FOLDER) - len(base) - len("/") - 8 - len("/proj")
    assert pad > 0, "the temporary folder has too long a name for the pictures"
    top = Path(tempfile.mkdtemp(prefix="w" * pad, dir=base))
    proj = top / "proj"
    proj.mkdir()
    assert len(str(proj)) == len(FOLDER)
    tools = tmp_path / "tools"                                     # a gh, so that the GitHub screen is the same everywhere
    tools.mkdir()
    (tools / "gh").write_text("#!/bin/sh\n")
    (tools / "gh").chmod(0o755)
    m = T.local(str(home / ".walls"), str(proj), home=str(home), env={"PATH": f"{tools}:/usr/bin:/bin"})
    got: Dict[str, str] = {}

    def keep(name: str, screen: str) -> None:
        screen = screen.replace(str(proj), FOLDER).replace(str(home), "/home/you")
        got[name] = "\n".join(line.rstrip() for line in screen.splitlines()).rstrip("\n")

    try:
        keep("first", m.until("Show what was refused"))
        keep("network", m.send(RIGHT, then="No network"))
        keep("a change", m.send(DOWN, DOWN, ENTER, then="New value apptainer.network"))
        keep("hosts", m.send(RIGHT, then="Add another host"))
        keep("a question", m.send(DOWN, ENTER, then="No, do not allow them"))
        time.sleep(0.7)                                            # keys right after a question are dropped
        m.send(UP, ENTER, then="[x] python")
        m.send(UP, UP, UP, ENTER, then="Host to allow")            # one host of four: a preset allowed in part
        m.send(b"claude.ai\r", then="No, do not allow")
        time.sleep(0.7)
        keep("hosts, some allowed", m.send(UP, ENTER, then="[-] claude"))
        keep("network, with a list", m.send(LEFT, then="No network"))
        m.send(LEFT, then="Show what was refused")
        keep("first, after changes", m.screen())
        keep("github", m.send(DOWN, RIGHT, then="The list of repositories"))
        m.send(LEFT, then="Show what was refused")
        keep("folders", m.send(DOWN, RIGHT, then="Add a folder a box can write"))
        m.send(DOWN, DOWN, ENTER, then="as a path")
        m.send(b"/usr/share\r", then="No, leave it as it is")
        keep("a change that weakens", m.screen())
        time.sleep(0.7)
        keep("folders, one added", m.send(UP, ENTER, then="Added /usr/share to mounts.ro"))
        m.send(LEFT, then="Show what was refused")
        keep("slurm", m.send(DOWN, RIGHT, then="Most CPUs"))
        keep("a switch", m.send(RIGHT, then="(x) Off"))
        m.send(LEFT, then="Most CPUs")
        keep("a value", m.send(DOWN, DOWN, DOWN, RIGHT, then="Change the value"))
        m.send(LEFT, then="Most CPUs")
        m.send(LEFT, then="Show what was refused")
        keep("variables", m.send(DOWN, RIGHT, then="Add a variable"))
        m.send(LEFT, then="Show what was refused")
        keep("box home", m.send(DOWN, RIGHT, then="(x) On"))
        m.send(LEFT, then="Show what was refused")
        keep("what was refused", m.send(DOWN, DOWN, DOWN, ENTER, then=KEYS))
        m.send(ENTER, then="Show what was refused")
        m.send(b"q")
        assert m.close(nudge=False) == 0
    finally:
        m.close()
        os.close(m.fd)
        shutil.rmtree(top, ignore_errors=True)
    return got


def test_the_screens_are_as_stored(tmp_path: Path) -> None:
    got = pictures(tmp_path)
    text = "".join(f"=== {name} ===\n{screen}\n\n" for name, screen in got.items())
    if os.environ.get("WALLS_UPDATE_SCREENS"):
        STORED.write_text(text, encoding="utf-8")
    stored = STORED.read_text(encoding="utf-8")
    for name, screen in got.items():
        assert f"=== {name} ===\n{screen}\n\n" in stored, f"the screen '{name}' is not as stored in {STORED.name}"
    assert text == stored
