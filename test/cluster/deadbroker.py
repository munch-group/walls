#!/usr/bin/env python3
"""walls dies between submitting a group and releasing it: what becomes of the held jobs.

    srun -t 50 ... python test/cluster/deadbroker.py DIR     # on a compute node; takes 35 minutes

DIR is a fresh folder made by ``setup.sh``.  A stand-in ``scontrol`` in
``DIR/bin`` (walls is pointed there with ``slurm.bin_dir``) stops at ``release``; walls is then killed (by its recorded
pid, as is the stand-in).  The two jobs of the group stay held, so nothing
runs.  The script waits the 30 minutes after which a count gives such jobs
up (`walls.broker.GROUP_HELD_FOR`), and looks before, half way and after.
Ledger numbers from 995000, account ``xy-drive``; the jobs are cancelled by
id at the end.
"""

from __future__ import annotations

import glob
import os
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from walls import broker as B  # noqa: E402

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
ctl = os.path.join(directory, "ctl")
bindir = os.path.join(directory, "bin")
ledger = os.path.join(home, "slurm")
w = os.path.join(directory, "w")
results = []
ids = []


def box(script):
    r = subprocess.run([w, "run", "--no-host-path", "--", "bash", "-c", script], cwd=proj, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, errors="replace", timeout=900)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-700:], flush=True)


def queue():
    out = subprocess.run(["squeue", "-h", "-j", ",".join(ids), "-o", "%i|%T|%r|%Q"], capture_output=True, text=True)
    return " ".join(out.stdout.split())


def folders():
    return sorted(glob.glob(os.path.join(ledger, "jobs", "*")))


def state():
    return [(B.claim_state(B.Path(d))[0], os.path.exists(os.path.join(d, B.GROUP_HELD))) for d in folders()[:2]]


def left():
    code, out, err = box("walls-limits | grep '^jobs_left='")
    return out


os.makedirs(ctl)
os.makedirs(bindir)
os.makedirs(ledger, exist_ok=True)
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n'
             f'bin_dir = "{bindir}"\n')
with open(os.path.join(ledger, "last-job-number"), "w") as fh:
    fh.write("995000\n")
with open(os.path.join(bindir, "scontrol"), "w") as fh:
    fh.write(f"#!/bin/bash\n# Stand-in for scontrol: the real one, but 'release' never comes back.\n"
             f"if [ \"$1\" = release ]; then echo $$ > {ctl}/release-reached; exec sleep 100000; fi\n"
             f"exec {shutil.which('scontrol')} \"$@\"\n")
os.chmod(os.path.join(bindir, "scontrol"), 0o755)
for name in ("sbatch", "squeue", "scancel", "sacct", "sinfo"):       # slurm.bin_dir must hold them all
    os.symlink(shutil.which(name), os.path.join(bindir, name))
with open(os.path.join(proj, "g.txt"), "w") as fh:
    fh.write("--wrap 'echo first > ran-1'\n--dependency=afterok:%1 --wrap 'echo second > ran-2'\n")

try:
    full = left()
    walls = subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", "sbatch --parsable --group g.txt; echo rc=$?"],
                             cwd=proj, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    flag = os.path.join(ctl, "release-reached")
    for _ in range(600):
        if os.path.exists(flag) and open(flag).read().strip():
            break
        time.sleep(0.5)
    reached = os.path.exists(flag)
    for d in folders():
        try:
            ids.append(open(os.path.join(d, "jobid")).read().strip())
        except OSError:
            pass
    if reached:
        os.kill(walls.pid, signal.SIGKILL)                      # walls, by the pid it was started with
        os.kill(int(open(flag).read()), signal.SIGTERM)         # and the stand-in that waits
    else:
        print("the stand-in was never reached:", walls.communicate(timeout=120))
        raise SystemExit("FAILS: walls was not stopped at the release")
    walls.wait(60)
    killed_at = time.time()
    time.sleep(20)
    report("walls was killed at the release: two jobs of the group exist, held, with their marks and no claim",
           reached and len(ids) == 2 and queue().count("|PENDING|JobHeldUser|0") == 2
           and state() == [("none", True), ("none", True)], f"{queue()}  {state()}")
    report("they count as live for now", full == "jobs_left=4" and left() == "jobs_left=2", f"{full} -> {left()}")

    time.sleep(max(0, killed_at + 900 - time.time()))
    report("after 15 minutes nothing has changed", left() == "jobs_left=2"
           and state() == [("none", True), ("none", True)], f"{left()}  {state()}")

    time.sleep(max(0, killed_at + B.GROUP_HELD_FOR + 60 - time.time()))
    after = left()
    report("after 31 minutes a count gives them up: they no longer count, and their scripts can never run",
           after == "jobs_left=4" and [s for s, _ in state()] == ["abandoned", "abandoned"], f"{after}  {state()}  {queue()}")
    code, out, err = box("sbatch --parsable --wrap true")
    if out.strip().isdigit():
        ids.append(out.strip())
    time.sleep(15)
    still = subprocess.run(["squeue", "-h", "-j", ",".join(ids[:2]), "-o", "%i"], capture_output=True, text=True).stdout.split()
    report("and the next submission cancels them", code == 0 and not still
           and not glob.glob(os.path.join(proj, "ran-*")), f"new job {out}; still listed: {still}; {err[-300:]}")
finally:
    if ids:
        subprocess.run(["scancel", *ids])
        print("cancelled at the end:", ids)
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
