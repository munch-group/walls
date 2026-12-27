#!/usr/bin/env python3
"""What is left of a box when walls ends in different ways (plan step B3, second part).

    python test/cluster/ending.py DIR                 # front end: --no-private-pid
    srun ... python test/cluster/ending.py DIR pid    # compute node: private process namespace
    ... ending.py DIR [pid] term                      # the signal cases only

DIR is a fresh folder made by ``setup.sh``.  No Slurm access, no job.  Each
case starts a box that runs a few long sleeps (one ordinary, one that cut
loose with ``setsid``, one daemon whose parent is gone, one from a copy of ``sleep`` named ``squashfuse``,
the name of a helper that walls never signals), ends walls in one way, and
lists which of the box's processes are there 15 seconds later.  They are
then ended by the script, by process number.

``tmux`` runs as a server of its own (``-L walls-test-<pid>``) and ``screen``
with a ``SCREENDIR`` of its own.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time

directory = os.path.realpath(sys.argv[1])
private = "pid" in sys.argv[2:]
short = "term" in sys.argv[2:]      # only the TERM and KILL cases
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
flag = [] if private else ["--no-private-pid"]
BOX = [w, "run", *flag, "--no-host-path", "--", "bash", "inbox.sh"]

IN_BOX = """
cp /usr/bin/sleep ./squashfuse
sleep 600 &
setsid sleep 601 &
./squashfuse 602 &
( setsid sleep 603 & )
echo ready > ready
wait
"""
NAMES = {"600": "ordinary", "601": "cut loose (setsid)", "602": "named squashfuse", "603": "daemon (setsid, parent gone)"}


def box_processes() -> list:
    """The test's own processes still there: ``(pid, what)``; found by DIR and by the sleeps' numbers."""
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                args = fh.read().decode("utf-8", "replace").split("\0")
            cwd = os.readlink(f"/proc/{pid}/cwd")
            with open(f"/proc/{pid}/comm") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        mine = cwd.startswith(directory) or any(directory in a for a in args)
        if not mine or "ending.py" in " ".join(args) or comm in ("srun", "slurmstepd"):
            continue
        what = NAMES.get(args[1]) if len(args) > 1 and comm in ("sleep", "squashfuse") else None
        found.append((int(pid), what or comm))
    return found


def wait_ready() -> bool:
    for _ in range(300):
        if os.path.exists(os.path.join(proj, "ready")):
            time.sleep(1)
            return True
        time.sleep(0.2)
    return False


def report(title: str) -> None:
    time.sleep(15)
    left = box_processes()
    print(f"{title}\n    left 15 s later: {sorted(what for _, what in left) or 'nothing'}")
    for pid, _ in left:
        for sig in (signal.SIGCONT, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    time.sleep(2)
    still = box_processes()
    if still:
        print(f"    NOT ENDED by the script: {still}")
    if os.path.exists(os.path.join(proj, "ready")):
        os.unlink(os.path.join(proj, "ready"))


def by_signal(sig: int, name: str) -> None:
    proc = subprocess.Popen(BOX, cwd=proj, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    if not wait_ready():
        print(f"{name}: the box did not start: {proc.stderr.read()[-300:] if proc.poll() is not None else ''}")
        proc.kill()
        return
    os.kill(proc.pid, sig)
    try:
        proc.wait(60)
        ended = f"walls ended with {proc.returncode}"
    except subprocess.TimeoutExpired:
        ended = "walls had not ended after 60 s"
    report(f"{name} to walls: {ended}")


def in_tmux(how: str) -> None:
    tmux = shutil.which("tmux")
    if not tmux:
        print("tmux: not on this host")
        return
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    base = [tmux, "-L", f"walls-test-{os.getpid()}", "-f", "/dev/null"]
    subprocess.run([*base, "new-session", "-d", "-s", "t", "-c", proj, " ".join(BOX)], env=env, cwd=proj)
    if not wait_ready():
        print(f"tmux, {how}: the box did not start")
    subprocess.run([*base, "kill-window" if how == "window closed" else "kill-server"], env=env,
                   stderr=subprocess.DEVNULL)
    report(f"tmux, {how}:")
    subprocess.run([*base, "kill-server"], env=env, stderr=subprocess.DEVNULL)


def in_screen(how: str) -> None:
    screen = shutil.which("screen")
    if not screen:
        print("screen: not on this host")
        return
    sdir = os.path.join(directory, "screens")
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    env = {**os.environ, "SCREENDIR": sdir}
    env.pop("STY", None)
    subprocess.run([screen, "-c", "/dev/null", "-dmS", "wt", *BOX], env=env, cwd=proj)
    if not wait_ready():
        print(f"screen, {how}: the box did not start")
    if how == "window closed":
        subprocess.run([screen, "-S", "wt", "-X", "kill"], env=env)
    else:
        out = subprocess.run([screen, "-ls"], env=env, capture_output=True, text=True).stdout
        pids = [line.split(".")[0].strip() for line in out.splitlines() if ".wt" in line]
        for pid in pids:
            os.kill(int(pid), signal.SIGKILL)      # the test's own screen server, by its number
    report(f"screen, {how}:")
    subprocess.run([screen, "-S", "wt", "-X", "quit"], env=env, stdout=subprocess.DEVNULL)
    subprocess.run([screen, "-wipe"], env=env, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    with open(os.path.join(proj, "inbox.sh"), "w") as fh:
        fh.write(IN_BOX)
    assert not box_processes(), box_processes()
    kind = "has its own" if private else "shares the host's"
    print(f"host {os.uname().nodename.split('.')[0]}, the box {kind} process namespace")
    by_signal(signal.SIGTERM, "TERM")
    by_signal(signal.SIGHUP, "HUP")
    by_signal(signal.SIGKILL, "KILL")
    for how in () if short else ("window closed", "server killed"):
        in_tmux(how)
    for how in () if short else ("window closed", "server killed"):
        in_screen(how)
    print(f"at the end: {box_processes() or 'nothing left'}")
