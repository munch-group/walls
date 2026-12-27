#!/usr/bin/env python3
"""What a box reaches of the host's processes, IPC and cgroup (plan step B3, third part).

    python test/cluster/sharedhost.py DIR              # front end: --no-private-pid
    srun ... python test/cluster/sharedhost.py DIR pid # compute node: private process namespace

DIR is a fresh folder made by ``setup.sh``.  No Slurm access, no job.

Of the user's own processes the box only counts: how many it sees, of how
many it can read the command line and the environment, and how many hold
an argument that looks like a secret.  Nothing of their text is printed or
kept.  Whether a process's root folder leads out of the box is tried on the
script's own process and a file the script made.  The IPC objects are the
script's own and are removed by it.  Of the cgroup only access is checked
(``access(2)``), and a folder of the test's own is made and removed if that
is allowed; nothing is written to a control file.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
private = len(sys.argv) > 2 and sys.argv[2] == "pid"
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")

IN_BOX = r'''
import os, re, sys
harness, outside, shm_key, posix_name = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
me = os.getuid()
seen = cmd = env = secret = 0
looks = re.compile(r"(?i)(token|secret|passw|apikey|api_key|bearer)|[A-Za-z0-9+/_-]{40,}")
mine = set()
pid = os.getpid()
while pid > 1:                       # the box's own processes are not counted
    mine.add(pid)
    try:
        pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        break
for p in os.listdir("/proc"):
    if not p.isdigit() or int(p) in mine:
        continue
    try:
        if os.stat(f"/proc/{p}").st_uid != me:
            continue
    except OSError:
        continue
    seen += 1
    try:
        args = open(f"/proc/{p}/cmdline", "rb").read().decode("utf-8", "replace").split("\0")
        cmd += 1
        secret += any(looks.search(a) for a in args[1:])
    except OSError:
        pass
    try:
        open(f"/proc/{p}/environ", "rb").read(1)
        env += 1
    except OSError:
        pass
print(f"processes of the user, outside the box, that the box sees: {seen}")
print(f"  command line readable: {cmd}; environment readable: {env}; "
      f"with an argument that looks like a secret: {secret}")
try:
    text = open(f"/proc/{harness}/root{outside}").read().strip()
    print(f"a file outside the walled folder, read through /proc/<pid>/root of a host process: yes ({text})")
except OSError as exc:
    print(f"a file outside the walled folder, read through /proc/<pid>/root of a host process: no ({exc.strerror})")
try:
    print("ptrace_scope:", open("/proc/sys/kernel/yama/ptrace_scope").read().strip())
except OSError:
    print("ptrace_scope: not readable")
try:
    keys = [line.split()[0] for line in open("/proc/sysvipc/shm").read().splitlines()[1:]]
    print("the host's SysV shared memory segment of the test is visible:", "yes" if shm_key in keys else "no")
except OSError as exc:
    print("SysV shared memory list not readable:", exc.strerror)
print("the host's POSIX shared memory file of the test is visible:",
      "yes" if os.path.exists("/dev/shm/" + posix_name) else "no")
rel = ""
for line in open("/proc/self/cgroup"):
    if line.startswith("0::"):
        rel = line.strip()[3:]
base = "/sys/fs/cgroup"
print("cgroup v2 mounted in the box:", "yes" if os.path.exists(base + "/cgroup.controllers") else "no")
here = base + rel
depth = 0
while True:
    row = []
    for name in ("cgroup.procs", "cgroup.freeze", "cgroup.kill", "memory.max"):
        path = os.path.join(here, name)
        row.append(f"{name} " + ("absent" if not os.path.exists(path) else "WRITABLE" if os.access(path, os.W_OK) else "not writable"))
    print(f"  cgroup {depth} level(s) above the box's own: folder {'WRITABLE' if os.access(here, os.W_OK) else 'not writable'}; " + "; ".join(row))
    if here.rstrip("/") == base or depth >= 8:
        break
    here, depth = os.path.dirname(here.rstrip("/")), depth + 1
own = base + rel
child = os.path.join(own, f"walls-test-{os.getpid()}")
try:
    os.mkdir(child)
    made = "yes"
    try:
        os.rmdir(child)
    except OSError as exc:
        made = f"yes, and it could NOT be removed ({exc.strerror}): {child}"
    print("the box can make a cgroup below its own:", made)
except OSError as exc:
    print(f"the box can make a cgroup below its own: no ({exc.strerror})")
'''

if __name__ == "__main__":
    outside = os.path.join(directory, "outside-the-walls.txt")
    with open(outside, "w") as fh:
        fh.write("host file\n")
    with open(os.path.join(proj, "look.py"), "w") as fh:
        fh.write(IN_BOX)
    shm = subprocess.run(["ipcmk", "-M", "4096", "-p", "0600"], capture_output=True, text=True).stdout
    shm_id = shm.strip().split()[-1] if shm.strip() else ""
    key = ""
    if shm_id:
        for line in open("/proc/sysvipc/shm").read().splitlines()[1:]:
            if line.split()[1] == shm_id:
                key = line.split()[0]
    posix = f"walls-test-{os.getpid()}"
    with open("/dev/shm/" + posix, "w") as fh:
        fh.write("x")
    kind = "has its own" if private else "shares the host's"
    print(f"host {os.uname().nodename.split('.')[0]}, the box {kind} process namespace")
    try:
        flag = [] if private else ["--no-private-pid"]
        r = subprocess.run([w, "run", *flag, "--no-host-path", "--", "python3", "look.py", str(os.getpid()), outside,
                            key or "none", posix], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=600)
        print(r.stdout.strip())
        if r.returncode != 0:
            print("the box ended with", r.returncode, r.stderr[-400:])
    finally:
        os.unlink("/dev/shm/" + posix)
        if shm_id:
            subprocess.run(["ipcrm", "-m", shm_id])
