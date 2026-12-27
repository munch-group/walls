#!/usr/bin/env python3
"""``sbatch --group FILE`` from a real box against real Slurm (group-submission.md).

    srun -t 30 ... python test/cluster/group.py DIR     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  Test jobs: at most four live at
once, a few seconds each; ledger numbers from 990000, account ``xy-drive``.
What is left is cancelled by id at the end.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
ledger = os.path.join(home, "slurm")
results = []


def box(script):
    r = subprocess.run([os.path.join(directory, "w"), "run", "--no-host-path", "--", "bash", "-c", script], cwd=proj,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=1500)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


def test_ids():
    out = subprocess.run(["squeue", "--me", "-h", "-o", "%A|%k"], capture_output=True, text=True).stdout
    return sorted({line.split("|")[0] for line in out.splitlines()
                   if line.split("|")[-1].startswith("walls:99") and len(line.split("|")[-1]) == 12})


def count():
    path = os.path.join(ledger, "submissions.json")
    return json.load(open(path))["total"] if os.path.exists(path) else 0


def write(name, text):
    path = os.path.join(proj, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


with open(os.path.join(home, "config.toml"), "a") as fh:
    # user_max_jobs: jobs from the user's other boxes count toward it; the folder's limit (4) is what is tried here
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(ledger, exist_ok=True)
with open(os.path.join(ledger, "last-job-number"), "w") as fh:
    fh.write("990000\n")
write("scripts/part.sh", "#!/bin/bash\necho part-$1-task-${SLURM_ARRAY_TASK_ID:-none}\n")
write("my group.txt", "# a gate: an array, and a job that compares when it is done\n"
                      "sbatch --array=1-2 -o part-%a.out scripts/part.sh tree\n\n"
                      "sbatch -o compare.out --dependency=afterok:%1 --wrap 'cat part-*.out | sort'\n")
try:
    code, out, err = box("ids=$(sbatch --parsable --group 'my group.txt') || { echo failed; exit 1; }; echo ids $ids; "
                         "set -- $ids; squeue -h -j $2 -o 'second: %T %r %E'; "
                         "for i in $(seq 60); do [ -z \"$(squeue -h -j $1,$2 2>/dev/null)\" ] && break; sleep 5; done; "
                         "sleep 15; echo compare: $(cat compare.out | tr '\\n' ' ')")
    words = out.split()
    ids = words[words.index("ids") + 1:][:2] if "ids" in words else []
    held = "JobHeldUser" in out
    report("a group of an array and a job that depends on it (%1): two ids, released, the dependency is the array's "
           "id, and all ran in order", len(ids) == 2 and not held and f"afterok:{ids[0]}" in out
           and "part-tree-task-1 part-tree-task-2" in out and count() == 2, out + "\n" + err[-300:])

    before = count()
    write("bad.txt", "--wrap 'echo fine'\n--time=600 --wrap 'echo too-long'\n")
    code, out, err = box("sbatch --group bad.txt; echo rc=$?")
    report("a line over a limit: the group is refused (never), the line is named, nothing is submitted",
           "rc=77" in out and "line 2 of the group" in err and count() == before and not test_ids(), out + " " + err[-400:])

    write("many.txt", "".join(f"--wrap 'sleep {n}'\n" for n in range(1, 6)))
    code, out, err = box("sbatch --group many.txt; echo rc=$?; walls-limits | grep -E '^(jobs_left|submissions_left)='")
    report("five lines where four jobs are allowed: refused (later) before anything is submitted",
           "rc=75" in out and "would add 5" in err and count() == before and not test_ids(), out + " " + err[-300:])

    write("rejected.txt", "--wrap 'echo first; sleep 20'\n--constraint=no-such-feature-here --wrap 'echo second'\n"
                          "--wrap 'echo third'\n")
    code, out, err = box("sbatch --group rejected.txt; echo rc=$?; sleep 8; squeue --me -h | wc -l | sed 's/^/listed=/'; "
                         "ls slurm-*.out 2>/dev/null | wc -l | sed 's/^/outputs=/'")
    time.sleep(10)
    left = test_ids()
    report("a line Slurm rejects: no job of the group is left and none ran; the line before it counts as a submission",
           "rc=0" not in out and "line 2 of the group was not taken by Slurm" in err and not left
           and "outputs=0" in out and count() == before + 1, f"{out}\n{err[-500:]}\nleft in the queue: {left}")

    before = count()
    code, out, err = box("sbatch --test-only --group 'my group.txt'; echo rc=$?")
    report("--test-only --group: Slurm's answer for each line, nothing submitted or counted",
           "rc=0" in out and err.count("line ") >= 2 and count() == before and not test_ids(), out + " " + err[-400:])
finally:
    left = test_ids()
    if left:
        subprocess.run(["scancel", *left])
        print("cancelled at the end:", left)
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
