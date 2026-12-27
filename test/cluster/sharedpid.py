#!/usr/bin/env python3
"""No Slurm access in a box that shares the host's processes (plan step C25).

    python test/cluster/sharedpid.py DIR frontend     # on a host without private process namespaces
    python test/cluster/sharedpid.py DIR node         # on a compute node (run it through srun)

DIR is a fresh folder made by ``setup.sh``.  No job is submitted: the box
only runs ``squeue``.  One line per case; exit code 0 if all hold.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
where = sys.argv[2]
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
config = os.path.join(directory, "wallshome", "config.toml")
results = []


def walls(*args):
    return subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=600)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-600:])


with open(config) as fh:
    text = fh.read()
if "[slurm]" not in text:
    with open(config, "a") as fh:
        fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\n')
os.makedirs(os.path.join(directory, "wallshome", "slurm"), exist_ok=True)
counter = os.path.join(directory, "wallshome", "slurm", "last-job-number")
if not os.path.exists(counter):
    with open(counter, "w") as fh:
        fh.write("980000\n")
inside = "squeue --me -h >/dev/null 2>&1; echo squeue=$?; readlink /proc/self/ns/pid"
ours = os.readlink("/proc/self/ns/pid")

if where == "frontend":
    r = walls("run", "--no-private-pid", "--", "bash", "-c", inside)
    report("shared processes, Slurm access on: refused, no box", r.returncode != 0 and "squeue=" not in r.stdout
           and "slurm.allow_shared_pid true --global" in r.stderr, r.stderr)
    r = walls("run", "--no-private-pid", "--dry-run")
    report("the dry run says the same", r.returncode != 0 and "slurm.allow_shared_pid" in r.stderr, r.stderr)
    r = walls("run", "--no-private-pid", "--no-slurm", "--", "bash", "-c", "command -v squeue; echo started")
    report("without Slurm access the box starts", "started" in r.stdout and "squeue" not in r.stdout.split("started")[0],
           r.stdout + r.stderr[-200:])
    r = walls("config", "set", "slurm.allow_shared_pid", "true")
    report("the setting cannot be given for one folder", r.returncode != 0, r.stdout + r.stderr)
    r = walls("config", "set", "slurm.allow_shared_pid", "true", "--global")
    report("the setting is taken for all folders", r.returncode == 0, r.stdout + r.stderr)
    r = walls("run", "--no-private-pid", "--", "bash", "-c", inside)
    report("with the setting: the box starts, squeue works, and walls warns",
           "squeue=0" in r.stdout and ours in r.stdout and "shares the host's processes" in r.stderr,
           r.stdout + r.stderr[-300:])
else:
    r = walls("run", "--", "bash", "-c", inside)
    report("a compute node: the probe finds a private namespace, the box has Slurm access",
           "squeue=0" in r.stdout and "pid:[" in r.stdout and ours not in r.stdout, r.stdout + r.stderr[-400:])
    r = walls("run", "--dry-run")
    report("the dry run says that the measurement happens at a real start",
           r.returncode == 0 and "first measures" in r.stderr, r.stderr[-300:])

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
