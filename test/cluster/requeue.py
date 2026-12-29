"""A job from a box cannot be requeued into a second, uncounted run (plan A10).

Usage: python requeue.py DIR     (DIR made by setup.sh, used for nothing else;
       run it with a Python that has walls' dependencies, it is used for walls too)

A box on a compute node submits one job that notes each of its runs in a
file and then sleeps. From the host this script reads ``Requeue`` from
``scontrol show job``, waits until the job runs, and asks Slurm to requeue
it. Either Slurm refuses (``Requeue=0``), or the job starts again and must
then refuse to run. In both cases the file holds one run.

Rules of OPEN-ITEMS-PLAN.md, section S: a ``WALLS_HOME`` of its own with its
own ledger numbers (970000 on), one test job, cleaned up by job id.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

ACCOUNT = "xy-drive"
BASE = 970000


def run(*cmd: str, timeout: float = 120) -> subprocess.CompletedProcess:
    """Run a command and return it with its output as text."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def state(job: str) -> str:
    """The job's state as squeue gives it, or "" when it is gone."""
    return run("squeue", "-h", "-j", job, "-o", "%T").stdout.strip()


def main(folder: str) -> int:
    area = Path(folder).resolve()
    home, proj = area / "wallshome", area / "proj"
    before = run("squeue", "--me", "-h", "-o", "%i %k").stdout.split("\n")
    print("live jobs with a walls: comment before the run:",
          [line for line in before if "walls:" in line] or "none")
    config = home / "config.toml"
    if "[slurm]" not in config.read_text():
        with open(config, "a") as fh:
            fh.write(f'\n[slurm]\nenabled = true\naccount = "{ACCOUNT}"\nmax_time = "00:10:00"\nuser_max_jobs = 200\n')
    (home / "slurm").mkdir(exist_ok=True)
    counter = home / "slurm" / "last-job-number"
    if not counter.exists():  # a second run in the same folder goes on counting
        counter.write_text(f"{BASE}\n")
    number = int(counter.read_text()) + 1
    (proj / "job.sh").write_text("#!/bin/bash\necho \"run on $(hostname) restart=${SLURM_RESTART_COUNT:-0}\" "
                                 f">> {proj}/runs.txt\nsleep 400\n")
    (proj / "inbox.sh").write_text("sbatch --parsable job.sh > jobid.txt 2> sbatch.err; echo sbatch=$?\n")
    for name in ("runs.txt", "jobid.txt"):
        (proj / name).unlink(missing_ok=True)

    box = subprocess.run(["srun", "-A", ACCOUNT, "-t", "10", "--mem", "4g", "-c", "1", "--chdir", str(proj),
                          str(area / "w"), "run", "--", "bash", "inbox.sh"],
                         capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL,
                         env={**os.environ, "PYTHON": os.environ.get("PYTHON", sys.executable)})
    print("box:", box.returncode, box.stdout.strip()[-200:], box.stderr.strip()[-400:])
    job = ""
    for _ in range(12):  # what the node wrote shows up here some seconds later (NFS)
        if (proj / "jobid.txt").exists() and (proj / "jobid.txt").read_text().strip():
            job = (proj / "jobid.txt").read_text().strip()
            break
        time.sleep(5)
    if not re.fullmatch(r"\d+", job):
        err = proj / "sbatch.err"
        print("no job id; sbatch said:", err.read_text()[-400:] if err.exists() else "(the box did not start)")
        return 1
    print("job", job)
    ok = True
    try:
        shown = run("scontrol", "show", "job", job).stdout
        requeue = re.search(r"Requeue=(\d)", shown)
        print("scontrol show job:", requeue.group(0) if requeue else "no Requeue field")
        ok &= bool(requeue and requeue.group(1) == "0")
        end = time.time() + 600
        while state(job) != "RUNNING" and time.time() < end:
            time.sleep(5)
        print("state:", state(job))
        time.sleep(15)  # let the job write its line
        asked = run("scontrol", "requeue", job)
        print("scontrol requeue:", asked.returncode, (asked.stdout + asked.stderr).strip())
        if asked.returncode == 0:
            end = time.time() + 600
            while time.time() < end:
                rows = run("sacct", "-j", job, "-X", "-n", "-D", "-o", "state,exitcode").stdout.split("\n")
                if len([r for r in rows if r.strip()]) > 1 and state(job) in ("", "FAILED", "COMPLETED"):
                    break
                time.sleep(10)
            print("sacct -D:", run("sacct", "-j", job, "-X", "-n", "-D", "-o", "state,exitcode").stdout.split())
        logs = sorted((home / "slurm" / "jobs" / str(number)).glob("wrapper-*.log"))
        text = "".join(p.read_text(errors="replace") for p in logs)
        print("wrapper log:", text.strip()[-400:] or "(empty)")
        if asked.returncode == 0:
            ok &= "has started before" in text
    finally:
        if state(job):
            print("scancel", job, run("scancel", job).returncode)
    time.sleep(30)  # NFS again
    runs = (proj / "runs.txt").read_text().splitlines() if (proj / "runs.txt").exists() else []
    print("runs of the script:", runs)
    ok &= len(runs) == 1
    print("RESULT:", "holds" if ok else "FAILS")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
