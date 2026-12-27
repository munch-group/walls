"""Run ``walls permissions`` on a pseudo-terminal: send keys, and read the screen as a terminal would show it."""

from __future__ import annotations

import fcntl
import os
import pty
import re
import select
import struct
import sys
import termios
import time
import warnings
from typing import Dict, List, Optional, Sequence, Tuple

UP, DOWN, RIGHT, LEFT, ENTER = b"\x1b[A", b"\x1b[B", b"\x1b[C", b"\x1b[D", b"\r"


def shown(data: bytes, columns: int = 100) -> List[str]:
    """What *data* leaves in sight on a terminal: the few sequences the menu writes are carried out, colours dropped.

    The terminal's other screen is a screen of its own: while it is on,
    what was printed before is out of sight, and it is back when it is off.
    """
    text = re.sub(r"\x1b\[[0-9;]*m", "", data.decode("utf-8", "replace"))
    screens = {False: {"lines": [[]], "row": 0, "col": 0}, True: {"lines": [[]], "row": 0, "col": 0}}
    other = False
    for part in re.split(r"(\x1b\[\?1049[hl]|\x1b\[\d*[AJH]|\r|\n)", text):
        s = screens[other]
        lines = s["lines"]
        if part == "\x1b[?1049h":
            other = True
            screens[True] = {"lines": [[]], "row": 0, "col": 0}
        elif part == "\x1b[?1049l":
            other = False
        elif part == "\r":
            s["col"] = 0
        elif part == "\n":
            s["row"] += 1
            while len(lines) <= s["row"]:
                lines.append([])
        elif part.startswith("\x1b[") and part.endswith("A"):
            s["row"] = max(s["row"] - int(part[2:-1] or 1), 0)
        elif part == "\x1b[H":
            s["row"] = s["col"] = 0
        elif part == "\x1b[2J":
            lines[:] = [[]]
        elif part.startswith("\x1b[") and part.endswith("J"):
            del lines[s["row"]][s["col"]:]
            del lines[s["row"] + 1:]
        else:
            for ch in part:
                line = lines[s["row"]]
                line.extend(" " * (s["col"] - len(line)))
                line[s["col"]:s["col"] + 1] = ch
                s["col"] += 1
    return ["".join(line).rstrip() for line in screens[other]["lines"]]


class Menu:
    """``walls permissions`` as a child on a pseudo-terminal.

    Parameters
    ----------
    command
        The command line that starts it.
    env
        Its environment.
    size
        ``(lines, columns)`` of the terminal.
    """

    def __init__(self, command: Sequence[str], env: Dict[str, str], size: Tuple[int, int] = (40, 100),
                 start: float = 60.0) -> None:
        self.columns = size[1]
        with warnings.catch_warnings():       # the child does nothing but start the command
            warnings.simplefilter("ignore", DeprecationWarning)
            self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execvpe(command[0], list(command), env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", size[0], size[1], 0, 0))
        self.out = b""
        self.cooked = termios.tcgetattr(self.fd)
        self.start = start

    def read(self, wait: float) -> bool:
        """Read for *wait* seconds; False when the child has closed the terminal."""
        end = time.time() + wait
        while time.time() < end:
            ready, _, _ = select.select([self.fd], [], [], 0.02)
            if ready:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return False
                if not data:
                    return False
                self.out += data
        return True

    def screen(self) -> str:
        return "\n".join(shown(self.out, self.columns))

    def until(self, text: str, wait: Optional[float] = None) -> str:
        """Read until the screen's last 25 lines hold *text*; the screen then."""
        end = time.time() + (wait or self.start)
        while time.time() < end:
            if text in "\n".join(self.screen().splitlines()[-25:]):
                self.read(0.05)
                return self.screen()
            if not self.read(0.05):
                break
        raise AssertionError(f"{text!r} did not appear:\n{self.screen()[-3000:]}")

    def send(self, *keys: bytes, then: Optional[str] = None) -> str:
        """Send *keys* one write each; wait for *then* on the screen, or a moment."""
        for key in keys:
            os.write(self.fd, key)
            self.read(0.08)
        if then is not None:
            return self.until(then, 20)
        self.read(0.3)
        return self.screen()

    def restored(self) -> bool:
        """Whether the terminal is in the mode it had before the menu."""
        try:
            return termios.tcgetattr(self.fd)[3] == self.cooked[3]
        except (termios.error, OSError):
            return False

    def close(self, nudge: bool = True) -> Optional[int]:
        """Leave the menu if it is still there; its exit status, or None when it had to be killed.

        Without *nudge* no ``q`` is typed while waiting: for a menu that was
        told to end already, where a ``q`` would be echoed by the terminal
        it has given back and show as its last output.
        """
        import signal

        for attempt in range(60):
            try:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                return None
            if pid:
                self.read(0.3)        # what it wrote last may not have been read yet
                return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status >> 8
            if attempt % 10 == 0 and nudge:
                try:
                    os.write(self.fd, b"q")
                except OSError:
                    pass
            if not self.read(0.1):
                time.sleep(0.1)       # the terminal is closed already: the child is about to end
        os.kill(self.pid, signal.SIGTERM)
        time.sleep(1)
        try:
            os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            pass
        return None


#: Starts walls from the source tree without the current folder on the module path (``python -P``, also before 3.11).
START = ("import sys; sys.path[:] = [p for p in sys.path if p]; from walls import menu; menu.BOX_INFO = '/nonexistent'; "
         "from walls.cli import walls; walls(prog_name='walls')")


def local(walls_home: str, cwd: str, *args: str, home: Optional[str] = None, term: str = "xterm",
          env: Optional[Dict[str, str]] = None, **kw) -> Menu:
    """The menu of this source tree, with a settings folder (and, for a test, a home) of its own."""
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    more = env or {}
    env = dict(os.environ, WALLS_HOME=walls_home, PYTHONPATH=src, TERM=term, LANG="C.UTF-8", LC_ALL="C.UTF-8",
               PYTHONIOENCODING="utf-8", COLORFGBG="15;0")      # a dark background, said without a question
    if home:
        env["HOME"] = home
    env.pop("NO_COLOR", None)
    env.pop("WALLS_BOX", None)
    env.update(more)
    here = os.getcwd()
    os.chdir(cwd)
    try:
        return Menu([sys.executable, "-c", START, "permissions", *args], env, **kw)
    finally:
        os.chdir(here)
