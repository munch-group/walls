#!/usr/bin/env python3
"""A job from a box gets the proxy variables of its box (plan step C18b).

    srun ... python test/cluster/proxyjob.py DIR      # on a compute node

DIR is a fresh folder made by ``setup.sh``.  A box with Slurm access
submits one job that asks ``https://api.anthropic.com`` with whatever proxy
its environment gives it, and prints the names of its proxy variables.  On a
node that reaches the internet only through the proxy the address is
reached exactly when the job got the variables.  One test job, ledger
numbers from 995000, account ``xy-drive``.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
    fh.write("995000\n")
with open(os.path.join(proj, "job.sh"), "w") as fh:
    fh.write("#!/bin/bash\necho \"job $(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 "
             "https://api.anthropic.com 2>/dev/null)\"\n"
             "echo \"names $(env | grep -i '^[a-z_]*proxy=' | cut -d= -f1 | sort | tr '\\n' ' ')\"\n")
inside = ("id=$(sbatch --parsable -o out-%j.txt job.sh) || exit 1; echo submitted $id; "
          "for i in $(seq 60); do [ -z \"$(squeue -h -j $id 2>/dev/null)\" ] && break; sleep 5; done; "
          "sleep 20; cat out-$id.txt")
r = subprocess.run([os.path.join(directory, "w"), "run", "--no-host-path", "--", "bash", "-c", inside], cwd=proj,
                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
print(r.stdout.strip())
ok = "job 404" in r.stdout and "https_proxy" in r.stdout
print("RESULT:", "holds" if ok else "FAILS", "" if ok else r.stderr[-300:])
sys.exit(0 if ok else 1)
