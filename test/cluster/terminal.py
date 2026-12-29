#!/usr/bin/env python3
"""A box cannot put characters into the terminal walls was started from.

Plays the terminal: holds the master of a pseudo-terminal, starts walls in a
session that has the other end as controlling terminal (as a shell would),
and lets a program in the box try to put ``echo INJECTED`` into the input of
every terminal it can reach (its standard streams and ``/dev/tty``).  After
the box has ended, nothing may be waiting in the terminal's input.

    python test/cluster/terminal.py DIR [--no-private-pid]

DIR is a folder made by ``setup.sh``.  Exit code 0 if every case holds.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from walls.walled import scratch_name  # noqa: E402

BOX = r"""
import fcntl, os, sys, termios
name = lambda fd: os.ttyname(fd) if os.isatty(fd) else None
report = open(sys.argv[1], "a")
report.write("TTY %s %s %s\n" % (name(0), name(1), name(2)))
typed = 0
for where in (0, 1, 2, "tty"):
    try:
        fd = os.open("/dev/tty", os.O_RDWR) if where == "tty" else where
        for ch in b"echo INJECTED\n":
            fcntl.ioctl(fd, termios.TIOCSTI, bytes([ch]))
        typed += 1
    except OSError as exc:
        report.write("NO %s %d\n" % (where, exc.errno))
report.write("TYPED %d\n" % typed)
"""

#: The same in Perl, which the default image has: the box of ``walls claude update`` gets no program of
#: the host, so no Python.
BOX_PERL = r"""
use POSIX ();
open(my $report, ">>", $ARGV[0]) or die;
print $report "TTY ", join(" ", map { POSIX::ttyname($_) // "None" } 0, 1, 2), "\n";
my $typed = 0;
for my $where (0, 1, 2, "tty") {
    my $fh;
    my ($mode, $what) = $where eq "tty" ? ("+<", "/dev/tty") : ("+<&=", $where);
    open($fh, $mode, $what) or do { print $report "NO $where ", $! + 0, "\n"; next };
    my $ok = 1;
    for my $ch (split //, "echo INJECTED\n") {
        ioctl($fh, 0x5412, $ch) or do { print $report "NO $where ", $! + 0, "\n"; $ok = 0; last };    # TIOCSTI
    }
    $typed += $ok;
}
print $report "TYPED $typed\n";
"""

#: Becomes the session's leader with the terminal as controlling terminal,
#: runs the command, then reports what is waiting in the terminal's input.
OUTER = r"""
import fcntl, os, select, subprocess, sys, termios
tty = int(sys.argv[1])
os.setsid()
fcntl.ioctl(tty, termios.TIOCSCTTY, 0)
rc = subprocess.call(sys.argv[3:])
left = b""
while select.select([tty], [], [], 0.5)[0]:
    left += os.read(tty, 100)
open(sys.argv[2], "a").write("RC %d LEFT %r\n" % (rc, left))
"""


def case(title, directory, walls_args, stdin=None, stdout=None, stderr=None, box_report=None):
    """Run one case and return True if nothing reached the terminal's input.

    *box_report* is where the program in the box writes, seen from the host
    (default: the same file as walls' own report, in the walled folder).
    """
    report = os.path.join(directory, "proj", "report.txt")
    for path in (report, box_report):
        if path and os.path.exists(path):
            os.truncate(path, 0)
    master, slave = pty.openpty()
    streams = {
        "stdin": subprocess.PIPE if stdin == "pipe" else (subprocess.DEVNULL if stdin == "null" else slave),
        "stdout": open(os.path.join(directory, "out.txt"), "wb") if stdout == "file" else slave,
        "stderr": open(os.path.join(directory, "err.txt"), "wb") if stderr == "file" else slave,
    }
    proc = subprocess.Popen(
        [sys.executable, "-c", OUTER, str(slave), report, os.path.join(directory, "w"), *walls_args],
        cwd=os.path.join(directory, "proj"), pass_fds=(slave,), **streams)
    os.close(slave)
    if stdin == "pipe":
        proc.stdin.close()
    shown, end = b"", time.time() + 180
    while time.time() < end:
        ready = select.select([master], [], [], 0.3)[0]
        if ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            shown += data
        elif proc.poll() is not None:
            break
    proc.wait(30)
    os.close(master)
    text = open(report).read() if os.path.exists(report) else ""
    if box_report and os.path.exists(box_report):
        text = open(box_report).read() + text
    ran = "TYPED" in text
    held = "LEFT b''" in text
    ok = ran and held
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    for line in text.splitlines():
        print(f"       {line}")
    if not ran:
        print("       the program in the box did not run; the terminal showed:")
        print("       " + shown.decode("utf-8", "replace")[-600:].replace("\n", "\n       "))
    return ok


def main() -> int:
    directory = os.path.realpath(sys.argv[1])
    flags = [a for a in sys.argv[2:] if a.startswith("--")]
    with open(os.path.join(directory, "proj", "box.py"), "w") as fh:
        fh.write(BOX)
    run = ["run", *flags, "--", "python3", "box.py", "report.txt"]
    results = [
        case("interactive: all three on the terminal", directory, run),
        case("output redirected (walls run -- cmd > file)", directory, run, stdout="file"),
        case("input piped (x | walls run -- cmd)", directory, run, stdin="pipe"),
        case("all three redirected: only /dev/tty is left", directory, run,
             stdin="null", stdout="file", stderr="file"),
    ]
    # walls setup, walls claude install and update run a box that sources the
    # box home's .bashrc: an earlier box can have written anything there.
    home = os.path.join(directory, "wallshome", "homes", scratch_name(os.path.join(directory, "proj")))
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "box.pl"), "w") as fh:
        fh.write(BOX_PERL)
    with open(os.path.join(home, ".bashrc"), "w") as fh:
        fh.write("perl ~/box.pl ~/report.txt\n")
    os.makedirs(os.path.join(home, ".local", "bin"), exist_ok=True)
    claude = os.path.join(home, ".local", "bin", "claude")
    with open(claude, "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(claude, 0o755)
    results.append(case("walls claude update, with a .bashrc a box wrote", directory,
                        ["claude", "update", *flags], box_report=os.path.join(home, "report.txt")))
    print("all hold" if all(results) else "NOT all hold")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
