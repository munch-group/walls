#!/usr/bin/env python3
"""Ordinary use of a box on a terminal still works: prompt, size, keys, signals.

    python test/cluster/usual.py DIR [--no-private-pid]

DIR is a folder made by ``setup.sh`` (its configuration sets the prompt this
script waits for).  Prints one line per check; read them, there is no verdict.
"""
import os, signal, struct, sys, time, fcntl, termios
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drive import drive
directory = os.path.realpath(sys.argv[1])
w = os.path.join(directory, "w"); os.chdir(os.path.join(directory, "proj"))
flags = sys.argv[2:]
def tail(s, n=5): return " | ".join(l.strip() for l in s.strip().splitlines()[-n:])
rc, s = drive([w, "run", *flags], [(b"[walls]", b"echo size $(stty size); tty; echo $BOX\r"), (b"size ", b"sleep 100\r"), (None, lambda p, m: time.sleep(1.5)), (None, b"\x03"), (None, b"echo after-ctrl-c $?\r"), (b"after-ctrl-c 130", b"exit 3\r")])
print("interactive shell: rc", rc, "::", "size 40 120" in s, "after-ctrl-c 130" in s, "::", [l for l in s.splitlines() if "size 4" in l or "/dev/" in l][:3])
def resize(p, m): fcntl.ioctl(m, termios.TIOCSWINSZ, struct.pack("HHHH", 25, 77, 0, 0)); os.kill(p.pid, signal.SIGWINCH)
rc, s = drive([w, "run", *flags], [(b"[walls]", resize), (None, lambda p, m: time.sleep(0.5)), (None, b"echo now $(stty size)\r"), (b"now ", b"exit\r")])
print("window resize: rc", rc, "::", "now 25 77" in s)
rc, s = drive([w, "run", *flags], [(b"[walls]", b"sleep 50 &\r"), (None, b"jobs; echo ctrlz-test\r"), (b"ctrlz-test", b"cat\r"), (None, lambda p, m: time.sleep(1)), (None, b"\x1a"), (None, b"echo stopped-ok; kill %2; exit\r"), (None, lambda p, m: time.sleep(1)), (None, b"exit\r")])
print("ctrl-z and job control: rc", rc, "::", "Stopped" in s, "stopped-ok" in s, "no job control" in s)
for sig in (signal.SIGTERM, signal.SIGHUP):
    t0 = time.time()
    rc, s = drive([w, "run", *flags], [(b"[walls]", b"sleep 300\r"), (None, lambda p, m: time.sleep(1.5)), (None, lambda p, m: os.kill(p.pid, sig))])
    print(sig.name, "to walls with a command running: rc", rc, "after %.1fs" % (time.time() - t0))
rc, s = drive([w, "run", *flags, "--", "sh", "-c", "printf 'A\\nB\\n'; exit 5"], [])
print("command on a terminal: rc", rc, "::", repr(s[-12:]))
