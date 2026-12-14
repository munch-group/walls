#!/usr/bin/env python3
"""``walls permissions`` with arrow keys through ``srun --pty``: keys whole, at once, in pieces, with noise.

usage: menukeys.py DIR [local]

Run on the front end.  DIR is a folder of the test's own; its ``walls-home``
is the settings folder (S1).  Each case starts one job (``srun --pty``, one
at a time) that runs the menu of this source tree on a compute node, sends
keys from here, and reads the screen and the settings file.  ``local``
runs the same cases without srun.  No box is started and nothing is asked
of the network.
"""

from __future__ import annotations

import fcntl
import os
import struct
import subprocess
import sys
import termios
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import ptymenu as T  # noqa: E402
from ptymenu import DOWN, ENTER, LEFT, RIGHT, UP  # noqa: E402

SRC = os.path.join(os.path.dirname(os.path.dirname(HERE)), "src")
base = os.path.abspath(sys.argv[1])
local = sys.argv[2:3] == ["local"]
home = os.path.join(base, "walls-home")
proj = os.path.join(base, "proj")
os.makedirs(proj, exist_ok=True)
env = dict(os.environ, WALLS_HOME=home, PYTHONPATH=SRC, TERM="xterm", LANG="C.UTF-8", LC_ALL="C.UTF-8")
env.pop("NO_COLOR", None)
PY = [sys.executable, "-P", "-m", "walls"]
SRUN = [] if local else ["srun", "-A", "xy-drive", "-t", "5", "--mem", "1g", "-c", "1", "-J", "walls-menukeys",
                         "--comment", "walls: test menukeys", "--pty"]
results = []


def walls(*args: str) -> str:
    return subprocess.run([*PY, *args], env=env, cwd=proj, capture_output=True, text=True).stdout


def value(key: str) -> str:
    return walls("config", "get", key).strip()


def reset() -> None:
    walls("config", "set", "install.allow_writable", "true", "--global")   # the source tree is under the home
    walls("config", "set", "apptainer.network", "host", "--global")
    walls("config", "unset", "apptainer.network")
    walls("net", "remove", "python", "conda", "github", "claude")


def start() -> T.Menu:
    here = os.getcwd()
    os.chdir(proj)
    try:
        menu = T.Menu([*SRUN, *PY, "permissions"], env, start=600)
    finally:
        os.chdir(here)
    menu.until("Show what was refused")
    return menu


def case(name: str):
    def wrap(fn):
        reset()
        menu = start()
        try:
            ok, said = fn(menu)
        except AssertionError as exc:
            ok, said = False, str(exc)[-600:]
        status = menu.close()
        back = menu.restored()
        os.close(menu.fd)
        results.append(ok and back)
        print(f"RESULT {'local' if local else 'srun '} {name:8} {'holds' if ok and back else 'FAILS'}  "
              f"exit {status}  terminal put back: {back}  {said}", flush=True)
    return wrap


PAUSE = "Enter: back to the menu"
#: Into the network screen and limit it (which is said, and read until Enter); then open the list and tick python.
WALK = [[RIGHT, DOWN, DOWN, ENTER], [ENTER, RIGHT, DOWN, ENTER]]
JUNK = [b"\x1b[24;80R", b"\x1b[?1;2c", b"\x1b]11;rgb:0000/0000/0000\x07", b"\x1b[200~", b"\x1b[1;5A", b"\x1bOP"]


def walk(menu: T.Menu, send) -> tuple:
    """Send the keys with *send*, part by part, and go on to the end; whether all of it held."""
    alone = menu.screen().startswith("Permissions for box in proj:\n")                            # the menu has the screen to itself
    send(WALK[0])
    said = menu.until(PAUSE)
    alone = alone and "Network of a box" not in said and "$ walls config set apptainer.network" in said
    send(WALK[1])
    asked = menu.until("No, do not allow them")
    time.sleep(0.7)      # keys in the first half second of the question are dropped
    alone = alone and asked.startswith("Allow the hosts of 'python'?\n")    # the question has the screen to itself
    assert "$ walls net allow python" in menu.send(UP, ENTER, then=PAUSE)
    menu.send(ENTER, then="> [x] python")
    limited, listed = value("apptainer.network"), value("network.allow")
    menu.send(DOWN, ENTER, then="No, do not allow them")                    # conda: asked, and answered No
    time.sleep(0.7)      # keys in the first half second of the question are dropped
    hosts = menu.send(ENTER, then="> [ ] conda")
    alone = alone and hosts.startswith("Hosts on the list\n") and "$ walls" not in hosts
    menu.send(LEFT, LEFT, then="Show what was refused")
    last = menu.send(LEFT)
    kept = "$ walls net allow python" in last and "Hosts on the list" not in last   # afterwards: what was done
    ok = limited == "relay" and "pypi.org:443" in listed and "conda" not in value("network.allow") and alone and kept
    return ok, (f"network {limited}, python on the list: {'pypi.org:443' in listed}, menu alone on its screen: "
                f"{alone}, commands in sight afterwards: {kept}")


@case("whole")
def _(menu):
    return walk(menu, lambda keys: [menu.send(key) for key in keys])


@case("burst")
def _(menu):
    return walk(menu, lambda keys: os.write(menu.fd, b"".join(keys)))


def in_pieces(menu: T.Menu, keys, gap: float) -> None:
    for key in keys:
        for i in range(len(key)):
            os.write(menu.fd, key[i:i + 1])
            time.sleep(gap)
        menu.read(0.3)


for gap in (5, 60):
    @case(f"split{gap}")
    def _(menu, gap=gap):
        return walk(menu, lambda keys: in_pieces(menu, keys, gap / 1000))


@case("noise")
def _(menu):
    return walk(menu, lambda keys: [menu.send(JUNK[i % len(JUNK)], key) for i, key in enumerate(keys)])


@case("resize")
def _(menu):
    def send(keys):
        fcntl.ioctl(menu.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 70, 0, 0))
        for key in keys:
            menu.send(key)
    return walk(menu, send)


@case("split200")
def _(menu):
    """Pieces further apart than the wait: arrows are lost.  Nothing that weakens may be written."""
    in_pieces(menu, [RIGHT, DOWN, DOWN, ENTER, ENTER, RIGHT, DOWN, ENTER, DOWN, DOWN, ENTER, ENTER], 0.2)
    menu.send(b"\x03")
    listed = value("network.allow")
    return listed == "", f"network {value('apptainer.network')}, on the list: {listed or 'nothing'}"


@case("ctrl-c")
def _(menu):
    menu.send(RIGHT, then="Network of a box")
    menu.send(b"\x03")
    return menu.out.rstrip().endswith(b"\x1b[?1049l"), "the ordinary screen is back"


print("ALL HOLD" if results and all(results) else "SOMETHING FAILS", flush=True)
sys.exit(0 if results and all(results) else 1)
