#!/usr/bin/env python3
"""apptainer.network = none holds in a box and in the job of a box (plan step C13a).

    srun ... python test/cluster/nonetjob.py DIR      # on a compute node

DIR is a fresh folder made by ``setup.sh``.  Two rounds, first with the
host's network, then with ``apptainer.network = none``.  In each a box with
Slurm access asks one address through the site's proxy, submits one job
that asks the same, waits for it with ``squeue`` and prints what the job
wrote.  With network both reach it; without, neither does, and the Slurm
commands of the box still work.  Two test jobs in all, ledger numbers from
990000, account ``xy-drive``.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
home = os.path.join(directory, "wallshome")
URL = "https://api.anthropic.com"
proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or ""
results = []


def walls(*args):
    return subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=900)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-600:])


if not proxy:
    print("no proxy on this host: run this on a compute node")
    sys.exit(2)
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
    fh.write("990000\n")
ask = f"curl -sS -o /dev/null -w '%{{http_code}}' --max-time 15 -x {proxy} {URL} 2>/dev/null"
with open(os.path.join(proj, "job.sh"), "w") as fh:
    fh.write(f"#!/bin/bash\necho \"job $({ask})\"\n")
inside = (f"echo \"box $({ask})\"; id=$(sbatch --parsable -o out-%j.txt job.sh) || exit 1; echo submitted $id; "
          "for i in $(seq 60); do [ -z \"$(squeue -h -j $id 2>/dev/null)\" ] && break; sleep 5; done; "
          "sleep 20; cat out-$id.txt")

r = walls("run", "--no-host-path", "--", "bash", "-c", inside)
report("with network: the box and its job reach the address through the proxy",
       "box 404" in r.stdout and "job 404" in r.stdout, r.stdout + r.stderr[-300:])
r = walls("config", "set", "apptainer.network", "none", "--global")
report("the setting is taken", r.returncode == 0, r.stderr)
r = walls("run", "--no-host-path", "--", "bash", "-c", inside)
report("network = none: the box reaches nothing, its Slurm commands work, and its job reaches nothing",
       "box 000" in r.stdout and "submitted" in r.stdout and "job 000" in r.stdout, r.stdout + r.stderr[-300:])

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
