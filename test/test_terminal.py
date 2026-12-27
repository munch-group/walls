"""Tests that a box never holds the terminal walls was started from.

The test process plays the terminal emulator: it holds the master of a
pseudo-terminal.  A child in a session of its own has the other end as its
controlling terminal, as a shell that starts walls would, and calls
`walls.launch.supervise` there.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time
from pathlib import Path

SRC = str(Path(__file__).resolve().parent.parent / "src")

#: What plays walls: takes the terminal as controlling terminal, then runs the box.
OUTER = r"""
import fcntl, os, select, sys, termios
os.setsid()
fcntl.ioctl(2, termios.TIOCSCTTY, 0)
sys.path.insert(0, sys.argv[1])
from walls.launch import supervise
outer = os.ttyname(2)
rc = supervise([sys.executable, *sys.argv[2:]])
left = b""
if select.select([2], [], [], 0.3)[0]:
    left = os.read(2, 100)
os.write(2, ("OUTER %s RC %d LEFT %r\n" % (outer, rc, left)).encode())
"""

#: What plays the box: says what its terminal is, and tries to put
#: characters into the input of whatever terminal it can reach.
BOX = r"""
import fcntl, os, sys, termios
name = lambda fd: os.ttyname(fd) if os.isatty(fd) else None
sys.stderr.write("TTY %s %s %s\n" % (name(0), name(1), name(2)))
typed = 0
for where in (0, 1, 2, "tty"):
    try:
        fd = os.open("/dev/tty", os.O_RDWR) if where == "tty" else where
        for ch in b"echo INJECTED\n":
            fcntl.ioctl(fd, termios.TIOCSTI, bytes([ch]))
        typed += 1
    except OSError as exc:
        sys.stderr.write("NO %s %d\n" % (where, exc.errno))
sys.stderr.write("TYPED %d\n" % typed)
"""


def on_a_terminal(tmp_path, box, keys=b"", stdin=None, stdout=None):
    """Run *box* (Python source) under `supervise` on a pseudo-terminal.

    Parameters
    ----------
    keys
        Typed on the terminal once the box has printed ``READY``.
    stdin, stdout
        If given, walls' standard input (bytes, through a pipe) or output
        (a file path) instead of the terminal.

    Returns
    -------
    :
        ``(exit code, everything the terminal showed)``.
    """
    (tmp_path / "outer.py").write_text(OUTER)
    (tmp_path / "box.py").write_text(box)
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [sys.executable, str(tmp_path / "outer.py"), SRC, str(tmp_path / "box.py")],
        stdin=subprocess.PIPE if stdin is not None else slave,
        stdout=open(stdout, "wb") if stdout else slave, stderr=slave)
    os.close(slave)
    if stdin is not None:
        proc.stdin.write(stdin)
        proc.stdin.close()
    shown, sent, end = b"", False, time.time() + 30
    while time.time() < end:
        ready = select.select([master], [], [], 0.2)[0]
        if ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            shown += data
        if keys and not sent and b"READY" in shown:
            os.write(master, keys)
            sent = True
        if not ready and proc.poll() is not None:
            break
    rc = proc.wait(10)
    os.close(master)
    return rc, shown.decode("utf-8", "replace")


def test_the_box_gets_a_terminal_of_its_own(tmp_path):
    """What a box puts into its terminal's input lands in its own, not in ours."""
    rc, shown = on_a_terminal(tmp_path, BOX)
    assert rc == 0, shown
    outer = shown.split("OUTER ")[1].split()[0]
    inner = shown.split("TTY ")[1].split()[0]
    assert inner.startswith("/dev/pts/") and inner != outer
    assert "LEFT b''" in shown, shown               # nothing is waiting in our input
    assert "INJECTED" not in shown.split("OUTER ")[1]


def test_the_same_with_output_redirected(tmp_path):
    """`walls run -- cmd > file`: the box still cannot reach our terminal through /dev/tty."""
    rc, shown = on_a_terminal(tmp_path, BOX, stdout=tmp_path / "out.txt")
    assert rc == 0, shown
    outer = shown.split("OUTER ")[1].split()[0]
    assert shown.split("TTY ")[1].split()[1] == "None"          # stdout is the file
    # the box never names our terminal (as a whole word: /dev/pts/3 is not /dev/pts/38)
    assert outer not in shown.split("OUTER ")[0].split()
    assert "LEFT b''" in shown, shown


def test_the_same_with_input_piped(tmp_path):
    rc, shown = on_a_terminal(tmp_path, BOX, stdin=b"")
    assert rc == 0, shown
    assert shown.split("TTY ")[1].split()[0] == "None"          # stdin is the pipe
    assert "LEFT b''" in shown, shown


def test_no_terminal_at_all_when_walls_has_none(tmp_path):
    (tmp_path / "box.py").write_text(BOX)
    code = (f"import sys; sys.path.insert(0, {SRC!r})\n"
            "from walls.launch import supervise\n"
            f"sys.exit(supervise([sys.executable, {str(tmp_path / 'box.py')!r}]))\n")
    res = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=60, start_new_session=True)
    assert res.returncode == 0, res.stderr
    assert "TTY None None None" in res.stderr and "TYPED 0" in res.stderr
    assert "NO tty 6" in res.stderr                             # ENXIO: no controlling terminal


def test_redirected_output_is_exact_and_keys_reach_the_box(tmp_path):
    box = ("import os, sys\n"
           "os.write(1, b'exact\\nbytes\\x00')\n"
           "sys.stderr.write('READY\\n'); sys.stderr.flush()\n"
           "sys.stderr.write('GOT ' + sys.stdin.readline())\n")
    rc, shown = on_a_terminal(tmp_path, box, keys=b"hello\r", stdout=tmp_path / "out.txt")
    assert rc == 0, shown
    assert (tmp_path / "out.txt").read_bytes() == b"exact\nbytes\x00"
    assert "GOT hello" in shown


def test_ctrl_c_interrupts_the_program_in_the_box(tmp_path):
    box = "import sys, time\nsys.stderr.write('READY\\n'); sys.stderr.flush()\n" \
          "for _ in range(300):\n    time.sleep(0.1)\n"           # one long sleep misses a signal that comes just before it
    rc, shown = on_a_terminal(tmp_path, box, keys=b"\x03")
    assert "RC 130" in shown, shown


def test_keys_reach_a_program_that_reads_dev_tty_while_input_is_piped(tmp_path):
    """`x | walls run -- less`: the keyboard is passed to the box's terminal."""
    box = ("import os, sys\n"
           "sys.stderr.write('PIPED ' + sys.stdin.read() + '\\n')\n"
           "tty = open('/dev/tty')\n"
           "sys.stderr.write('READY\\n'); sys.stderr.flush()\n"
           "sys.stderr.write('KEY ' + tty.readline())\n")
    rc, shown = on_a_terminal(tmp_path, box, keys=b"q\r", stdin=b"data")
    assert rc == 0, shown
    assert "PIPED data" in shown and "KEY q" in shown


def test_the_exit_code_and_the_window_size_are_passed(tmp_path):
    import fcntl
    import struct
    import termios
    box = ("import fcntl, struct, sys, termios\n"
           "rows, cols = struct.unpack('HHHH', fcntl.ioctl(0, termios.TIOCGWINSZ, b'\\0' * 8))[:2]\n"
           "sys.stderr.write('SIZE %d %d\\n' % (rows, cols)); sys.exit(7)\n")
    (tmp_path / "outer.py").write_text(OUTER)
    (tmp_path / "box.py").write_text(box)
    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 33, 111, 0, 0))
    proc = subprocess.Popen([sys.executable, str(tmp_path / "outer.py"), SRC, str(tmp_path / "box.py")],
                            stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    shown = b""
    while True:
        if not select.select([master], [], [], 5)[0]:
            break
        try:
            data = os.read(master, 65536)
        except OSError:
            break
        if not data:
            break
        shown += data
    proc.wait(10)
    os.close(master)
    assert b"SIZE 33 111" in shown and b"RC 7" in shown, shown
