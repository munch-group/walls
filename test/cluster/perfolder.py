#!/usr/bin/env python3
"""A box handles the jobs of its own folder, and sees no job's command or folder (plan step C14).

    srun ... python test/cluster/perfolder.py DIR      # on a compute node

DIR is a fresh folder made by ``setup.sh``.  One ``WALLS_HOME``, two walled
folders (``proj`` and ``proj2``).  The box of ``proj`` submits one job
(three minutes of ``sleep``).  The box of ``proj2`` may not cancel it, show
it or read its log; both boxes see it in ``squeue`` and ``sacct`` with the
fields on the list, and not its command, working folder or comment.  The
calls gwf makes (``squeue --format=%i;%t``, ``sacct --format=jobid,state``)
are among those tried; gwf itself is not in the test image.  One test job,
ledger numbers from 950000, account ``xy-drive``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
one, two = os.path.join(directory, "proj"), os.path.join(directory, "proj2")
results = []
job = ""


def box(folder, script):
    r = subprocess.run([os.path.join(directory, "w"), "run", "--no-host-path", "--", "bash", "-c", script], cwd=folder,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail and not ok:
        print("       " + detail.replace("\n", "\n       ")[-500:])


try:
    os.makedirs(two, exist_ok=True)
    with open(os.path.join(home, "config.toml"), "a") as fh:
        fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
    os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
    with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
        fh.write("950000\n")
    with open(os.path.join(one, "job.sh"), "w") as fh:
        fh.write("#!/bin/bash\nsleep 180\n")
    code, out, err = box(one, "sbatch --parsable job.sh")
    job = out.splitlines()[-1] if code == 0 and out else ""
    report("the box of proj submits a job", job.isdigit(), out + err)

    for title, cmd in (("cancel", f"scancel {job}"), ("show", f"scontrol show job {job}"),
                       ("read the log of", f"walls-job-log {job}")):
        code, out, err = box(two, cmd)
        report(f"the box of proj2 may not {title} it", code != 0 and "another walled folder" in err, out + err)
    for fields in ("squeue -o '%i %o'", "squeue -o '%i %Z'", "squeue -o '%k'", "squeue -o %all",
                   "squeue -O jobid,command", "squeue --yaml", "sacct -o jobid,workdir", "sacct -o jobid,submitl",
                   "sacct -o ALL", "sacct -o jobid,s"):
        code, out, err = box(two, fields)
        report(f"refused: {fields}", code != 0 and "box" in err and not out, out[:200] + err)
    for where, folder in (("proj2", two), ("proj", one)):
        code, out, err = box(folder, f"squeue -h --format='%i;%t'; echo --; sacct -n -P -X --format=jobid,state -j {job}; "
                                     "echo --; squeue -h; echo --; squeue -h -O jobid,state,timeleft")
        parts = out.split("--")
        report(f"the box of {where} sees the job with the fields gwf asks for, the default ones and named ones",
               code == 0 and len(parts) == 4 and all(job in p for p in parts), out + err)
        code, out, err = box(folder, f"squeue --json -j {job}; echo ==; sacct --json -X -j {job}")
        try:
            a, b = (json.loads(t) for t in out.split("=="))
            keys = set(a["jobs"][0]) | set(b["jobs"][0])
            hidden = keys & {"command", "current_working_directory", "comment", "submit_line", "script",
                             "working_directory", "standard_output", "stdout", "stdout_expanded"}
            ok = (a["jobs"][0]["job_id"] == int(job) and b["jobs"][0]["job_id"] == int(job) and not hidden
                  and "meta" not in a and directory not in out)
            detail = f"hidden keys shown: {sorted(hidden)}"
        except (ValueError, KeyError, IndexError) as exc:
            ok, detail = False, f"{exc!r} {out[:300]} {err}"
        report(f"the box of {where} gets --json without command, folders, comment or script", ok, detail)
    code, out, err = box(one, f"scontrol show job {job} | grep -c JobId; walls-job-log {job} >/dev/null; "
                              f"scancel {job}; echo cancel=$?")
    report("the box of proj shows, reads and cancels its own job", code == 0 and "cancel=0" in out, out + err)
finally:
    if job.isdigit():
        subprocess.run(["scancel", job], stderr=subprocess.DEVNULL)
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
