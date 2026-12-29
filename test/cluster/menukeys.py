#!/usr/bin/env python3
"""``walls permissions`` with arrow keys through ``srun --pty``: keys whole, at once, in pieces, with noise.

usage: menukeys.py DIR [local]

Run on the front end.  DIR is a folder of the test's own; its ``walls-home``
is the settings folder (S1).  Each case starts one job (``srun --pty``, one
at a time) that runs the menu of this source tree on a compute node, sends
keys from here, and reads the screen and the settings file.  ``local``
runs the same cases without srun.  No box is started and nothing is asked
of the network.

Beside the keys: a terminal that is not UTF-8 (``latin1``), the menu in a
pane of ``tmux`` (a server of the test's own, ``tmux -L walls-test-PID``,
with no configuration file read), and, with srun only, the job cancelled
while a question is open (``cancel``; by its job id).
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
env.pop("WALLS_BOX", None)
PY = [sys.executable, "-P", "-m", "walls"]
#: For the menu: `local` may run in a box, where walls would not open it.
MENU = [sys.executable, "-c", T.START]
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
    walls("net", "remove", "python", "conda", "claude")


def start(environ: dict) -> T.Menu:
    here = os.getcwd()
    os.chdir(proj)
    try:
        menu = T.Menu([*SRUN, *MENU, "permissions"], environ, start=600)
    finally:
        os.chdir(here)
    menu.until("Show what was refused")
    return menu


def case(name: str, environ: dict = env):
    def wrap(fn):
        reset()
        menu = start(environ)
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


#: What the line below the menu says after the network was limited, and after python was allowed.
LIMITED = "New value apptainer.network = relay"
ALLOWED = "to network.allow; written to"
#: Into the network screen and limit it (said in a line below the menu); then open the list and tick python.
WALK = [[RIGHT, DOWN, DOWN, ENTER], [RIGHT, DOWN, ENTER]]
JUNK = [b"\x1b[24;80R", b"\x1b[?1;2c", b"\x1b]11;rgb:0000/0000/0000\x07", b"\x1b[200~", b"\x1b[1;5A", b"\x1bOP"]


def walk(menu: T.Menu, send) -> tuple:
    """Send the keys with *send*, part by part, and go on to the end; whether all of it held."""
    alone = menu.screen().lstrip("\n ").startswith("Permissions for box in proj\n")                            # the menu has the screen to itself
    send(WALK[0])
    said = menu.until(LIMITED)
    alone = alone and said.lstrip("\n ").startswith("Network\n") and "$ walls" not in said
    send(WALK[1])
    asked = menu.until("No, do not allow them")
    time.sleep(0.7)      # keys in the first half second of the question are dropped
    alone = alone and asked.lstrip("\n ").startswith("Allow the hosts of 'python'?\n")    # the question has the screen to itself
    assert "> [x] python" in menu.send(UP, ENTER, then=ALLOWED)
    limited, listed = value("apptainer.network"), value("network.allow")
    menu.send(DOWN, ENTER, then="No, do not allow them")                    # conda: asked, and answered No
    time.sleep(0.7)      # keys in the first half second of the question are dropped
    hosts = menu.send(ENTER, then="> [ ] conda")
    alone = alone and hosts.lstrip("\n ").startswith("Hosts on the list\n") and "$ walls" not in hosts
    menu.send(LEFT, LEFT, then="Show what was refused")
    last = menu.send(b"q")
    kept = ALLOWED in " ".join(last.split()) and "Hosts on the list" not in last and "$ walls" not in last   # afterwards: what was written
    ok = limited == "relay" and "pypi.org:443" in listed and "conda" not in value("network.allow") and alone and kept
    return ok, (f"network {limited}, python on the list: {'pypi.org:443' in listed}, menu alone on its screen: "
                f"{alone}, what was written in sight afterwards: {kept}")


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
    menu.send(RIGHT, then="Network\n")
    menu.send(b"\x03")
    return menu.out.rstrip().endswith(b"\x1b[?1049l"), "the ordinary screen is back"


def latin1() -> str:
    """A locale of this machine that is not UTF-8, or '' when it has none."""
    names = subprocess.run(["locale", "-a"], capture_output=True, text=True, errors="replace").stdout.split()
    for name in names:
        if name.lower().replace("-", "").endswith(("iso88591", "iso885915")):
            return name
    return ""


if latin1():
    @case("latin1", dict(env, LANG=latin1(), LC_ALL=latin1(), PYTHONUTF8="0", PYTHONCOERCECLOCALE="0"))
    def _(menu):
        """A terminal that is not UTF-8: no character outside ASCII is written, and the keys do the same."""
        ok, said = walk(menu, lambda keys: [menu.send(key) for key in keys])
        plain = all(byte < 128 for byte in menu.out)
        return ok and plain and b"   ->" in menu.out, f"{said}, ASCII only: {plain}"
else:
    print("RESULT       latin1   not run: no locale that is not UTF-8 on this machine", flush=True)


if not local:
    @case("cancel")
    def _(menu):
        """The job is cancelled while a question is open: nothing is written, and the terminal is put back."""
        menu.send(RIGHT, DOWN, DOWN, ENTER, then=LIMITED)
        menu.send(RIGHT, DOWN, ENTER, then="No, do not allow them")
        jobs = subprocess.run(["squeue", "-h", "-u", os.environ["USER"], "-n", "walls-menukeys", "-o", "%i"],
                              capture_output=True, text=True).stdout.split()
        assert len(jobs) == 1, f"expected one test job, found {len(jobs)}"
        subprocess.run(["scancel", jobs[0]], check=True)
        for _ in range(600):                                  # until srun has ended
            pid, _status = os.waitpid(menu.pid, os.WNOHANG)
            if pid:
                break
            if not menu.read(0.1):
                time.sleep(0.1)
        listed, kind = value("network.allow"), value("apptainer.network")
        ok = bool(pid) and "pypi" not in listed and kind == "relay"
        return ok, f"srun ended: {bool(pid)}, python on the list: {'pypi' in listed}, settings read: network {kind}"


def in_tmux() -> None:
    """The walk in a pane of tmux: keys by ``send-keys``, the screen by ``capture-pane``."""
    import shlex
    import shutil

    name = "tmux"
    if not shutil.which("tmux"):
        print(f"RESULT       {name:8} not run: no tmux on this machine", flush=True)
        return
    reset()
    sock = f"walls-test-{os.getpid()}"

    def tmux(*args: str) -> str:
        return subprocess.run(["env", "-u", "TMUX", "tmux", "-L", sock, "-f", "/dev/null", *args], env=env, cwd=proj,
                              capture_output=True, text=True).stdout

    def screen() -> str:
        return tmux("capture-pane", "-p", "-t", "m")

    def until(text: str, wait: float = 600) -> str:
        end = time.time() + wait
        while time.time() < end:
            if text in screen():
                time.sleep(0.2)
                return screen()
            time.sleep(0.2)
        raise AssertionError(f"{text!r} did not appear in the pane:\n{screen()[-1500:]}")

    def keys(*names: str, then: str) -> str:
        for key in names:
            tmux("send-keys", "-t", "m", key)
            time.sleep(0.1)
        return until(then)

    ok, said = False, ""
    try:
        tmux("new-session", "-d", "-s", "m", "-x", "100", "-y", "40", "bash", "--norc", "--noprofile")
        line = " ".join(shlex.quote(part) for part in [*SRUN, *MENU, "permissions"])
        tmux("send-keys", "-t", "m", f"{line}; echo ended $?", "Enter")
        first = until("Show what was refused")
        alone = first.lstrip("\n").lstrip(" ").startswith("Permissions for box in proj")
        keys("Right", "Down", "Down", "Enter", then=LIMITED)
        keys("Right", "Down", "Enter", then="No, do not allow them")
        time.sleep(0.7)      # keys in the first half second of the question are dropped
        hosts = keys("Up", "Enter", then="> [x] python")
        arrows = "\u2191\u2193 move" in hosts                           # the terminal in the pane is UTF-8
        limited, listed = value("apptainer.network"), value("network.allow")
        keys("Left", "Left", then="Show what was refused")
        last = keys("q", then="ended 0")
        kept = ALLOWED in " ".join(last.split()) and "Hosts on the list" not in last
        ok = limited == "relay" and "pypi.org:443" in listed and alone and kept and arrows
        said = (f"network {limited}, python on the list: {'pypi.org:443' in listed}, menu alone on its screen: {alone}, "
                f"what was written in sight afterwards: {kept}")
    except AssertionError as exc:
        said = str(exc)[-600:]
    finally:
        tmux("kill-server")                                              # the test's own server, by its socket
    results.append(ok)
    print(f"RESULT {'local' if local else 'srun '} {name:8} {'holds' if ok else 'FAILS'}  {said}", flush=True)


in_tmux()

print("ALL HOLD" if results and all(results) else "SOMETHING FAILS", flush=True)
sys.exit(0 if results and all(results) else 1)
