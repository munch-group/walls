#!/usr/bin/env python3
"""``walls menu`` with arrow keys through ``srun --pty``: keys whole, at once, in pieces, with noise.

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
    walls("net", "remove", "python", "conda", "github", "claude")


def start() -> T.Menu:
    here = os.getcwd()
    os.chdir(proj)
    try:
        menu = T.Menu([*SRUN, *PY, "menu"], env, start=600)
    finally:
        os.chdir(here)
    menu.until("Check the installation")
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


#: Into the network screen, limit it, open the list, tick python; then the word, untick, and out.
WALK = [RIGHT, DOWN, DOWN, ENTER, RIGHT, DOWN, ENTER]


def after_walk(menu: T.Menu) -> tuple:
    menu.until("Type yes to change it:")
    assert "$ walls net allow python" in menu.screen()
    menu.send(b"yes\r", then="> [x] python")
    limited, listed = value("apptainer.network"), value("network.allow")
    menu.send(DOWN, ENTER, then="Type yes to change it:")                 # conda: asked, and not given the word
    menu.send(b"\r", then="> [ ] conda")
    menu.send(LEFT, LEFT, then="Check the installation")
    menu.send(LEFT)
    ok = "relay" in limited and "pypi.org:443" in listed and "conda" not in value("network.allow")
    return ok, f"network {limited}, python on the list: {'pypi.org:443' in listed}"


@case("whole")
def _(menu):
    for key in WALK:
        menu.send(key)
    return after_walk(menu)


@case("burst")
def _(menu):
    os.write(menu.fd, b"".join(WALK))
    return after_walk(menu)


for gap in (5, 60):
    @case(f"split{gap}")
    def _(menu, gap=gap):
        for key in WALK:
            for i in range(len(key)):
                os.write(menu.fd, key[i:i + 1])
                time.sleep(gap / 1000)
            menu.read(0.3)
        return after_walk(menu)


@case("noise")
def _(menu):
    junk = [b"\x1b[24;80R", b"\x1b[?1;2c", b"\x1b]11;rgb:0000/0000/0000\x07", b"\x1b[200~", b"\x1b[1;5A", b"\x1bOP"]
    for i, key in enumerate(WALK):
        menu.send(junk[i % len(junk)], key)
    return after_walk(menu)


@case("resize")
def _(menu):
    for i, key in enumerate(WALK):
        if i == 3:
            fcntl.ioctl(menu.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 70, 0, 0))
        menu.send(key)
    return after_walk(menu)


@case("split200")
def _(menu):
    """Pieces further apart than the wait: arrows are lost.  Nothing that weakens may be written."""
    for key in [RIGHT, DOWN, DOWN, ENTER, RIGHT, DOWN, ENTER, DOWN, DOWN, ENTER]:
        for i in range(len(key)):
            os.write(menu.fd, key[i:i + 1])
            time.sleep(0.2)
        menu.read(0.3)
    menu.send(b"\x03")
    listed = value("network.allow")
    return listed == "", f"network {value('apptainer.network')}, on the list: {listed or 'nothing'}"


@case("ctrl-c")
def _(menu):
    menu.send(RIGHT, then="Network of a box")
    menu.send(b"\x03")
    return True, ""


print("ALL HOLD" if results and all(results) else "SOMETHING FAILS", flush=True)
sys.exit(0 if results and all(results) else 1)
