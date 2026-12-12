#!/usr/bin/env python3
"""What Slurm says about a held job, with and without a dependency, and whether its owner can release it.

    python test/cluster/held.py            # on the front end; takes two minutes

`sbatch --group` submits its lines held; a later count asks Slurm whether a
job of a group whose broker died is still held (`Broker._left_held`).  This
shows what there is to ask for.  Two test jobs (`true`, one minute, comment
``walls:test-held``, account ``xy-drive``), cancelled by id at the end.
"""

from __future__ import annotations

import subprocess
import sys
import time

FORMAT = "%i|%T|%r|%Q|%E"


def run(*argv: str) -> str:
    r = subprocess.run(argv, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def submit(*options: str) -> str:
    return run("sbatch", "--parsable", "-A", "xy-drive", "-t", "1", "--mem", "100m", "--comment", "walls:test-held",
               "-o", "/dev/null", "--hold", *options, "--wrap", "true").split(";")[0]


first = submit()
second = submit(f"--dependency=afterok:{first}")
ids = f"{first},{second}"
try:
    print("id|state|reason|priority|dependency")
    for wait in (0, 5, 90):
        time.sleep(wait)
        print(f"after {wait:>2} s:", run("squeue", "-h", "-j", ids, "-o", FORMAT).replace("\n", "   "), flush=True)
    print("release:", run("scontrol", "release", ids) or "no complaint")
    time.sleep(3)
    print("released: ", run("squeue", "-h", "-j", ids, "-o", FORMAT).replace("\n", "   "))
finally:
    print("cancelled:", ids, run("scancel", first, second))
sys.exit(0)
