#!/usr/bin/env python3
"""The fixes of the third Slurm review, from a box against a real broker (plan step B2).

    srun -t 60 ... python test/cluster/review3.py DIR [noflood]     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  Test jobs: one array of two
tasks and two single jobs, a few seconds each; ledger numbers from 930000,
account ``xy-drive``.  What is left is cancelled by id at the end.
"""

from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from walls.walled import scratch_name  # noqa: E402

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
ledger = os.path.join(home, "slurm")
src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")
results = []


def walls(*args, env=None, timeout=2700):
    r = subprocess.run([os.path.join(directory, "w"), *args], cwd=proj, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, errors="replace", timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def box(script, *options, env=None):
    return walls("run", "--no-host-path", *options, "--", "bash", "-c", script, env=env)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-700:], flush=True)


def test_ids():
    out = subprocess.run(["squeue", "--me", "-h", "-o", "%A|%k"], capture_output=True, text=True).stdout
    return sorted({line.split("|")[0] for line in out.splitlines()
                   if line.split("|")[-1].startswith("walls:93") and len(line.split("|")[-1]) == 12})


with open(os.path.join(home, "config.toml"), "a") as fh:
    # user_max_jobs: the owner's own jobs from boxes count toward the cap for all boxes: out of the way
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(ledger, exist_ok=True)
with open(os.path.join(ledger, "last-job-number"), "w") as fh:
    fh.write("930000\n")
try:
    # 1. a flood of refused requests with long arguments (about a second each: 25 minutes; 'noflood' leaves it out)
    if "noflood" not in sys.argv:
        code, out, err = box("pad=$(head -c 900 /dev/zero | tr '\\0' x); "
                             "for i in $(seq 8); do (for j in $(seq 190); do squeue --no-such-option-$pad "
                             ">/dev/null 2>&1; done) & done; wait; echo flood-done")
        sizes = {n: os.path.getsize(os.path.join(ledger, n)) for n in os.listdir(ledger) if n.startswith("broker.log")}
        report("1520 refused requests with long arguments: broker.log stays bounded and is rotated",
               "flood-done" in out and 0 < sizes.get("broker.log", 0) <= 1100000 and "broker.log.1" in sizes
               and set(sizes) <= {"broker.log", "broker.log.1"}, f"{sizes} {err[-200:]}")

    # 2. control characters and a line break, from the box into the log and the job list
    code, out, err = box("squeue $'--bad\\e[31mred\\a' ; echo rc1=$?; "
                         "sbatch --job-name=$'two\\nlines' --wrap true; echo rc2=$?; "
                         "sbatch --parsable --job-name=plain -o $'out\\e[31m-%j.txt' --wrap true; echo rc3=$?")
    report("a job name with a line break is refused", "rc2=77" in out or ("rc2=" in out and "rc2=0" not in out), out + err[-300:])
    shown = b""
    for sub in ("log", "jobs"):
        r = subprocess.run([os.path.join(directory, "w"), "slurm", sub], cwd=proj, capture_output=True)
        shown += r.stdout + r.stderr
    report("'walls slurm log' and 'walls slurm jobs' print no control characters of the box's choosing",
           b"\x1b" not in shown and b"\x07" not in shown and b"--bad" in shown, f"{len(shown)} bytes shown")

    # 3. walls-job-log 12_1 does not show task 10
    code, out, err = box("id=$(sbatch --parsable --array=1,10 --wrap 'echo task') || exit 1; "
                         "for i in $(seq 60); do [ -z \"$(squeue -h -j $id 2>/dev/null)\" ] && break; sleep 5; done; "
                         "sleep 20; echo \"one: $(walls-job-log ${id}_1 2>&1 | wc -c)\"; "
                         "walls-job-log $id 2>&1 | grep -c '^== wrapper' | sed 's/^/both: /'; "
                         "walls-job-log ${id}_1 2>&1 | grep -c '^== wrapper' | sed 's/^/headers-for-one: /'")
    report("walls-job-log ID_1 shows the log of task 1 alone; walls-job-log ID shows both tasks",
           "both: 2" in out and "headers-for-one: 0" in out, out + err[-300:])

    # 4. an unreadable count of submissions
    counts = os.path.join(ledger, "submissions.json")
    mode = os.stat(counts).st_mode & 0o777
    os.chmod(counts, 0)
    try:
        code, out, err = box("sbatch --parsable --wrap true; echo rc=$?")
    finally:
        os.chmod(counts, mode)
    report("with submissions.json unreadable nothing is submitted, and the box is told",
           "rc=0" not in out and "refused" in err, out + " " + err[-300:])

    # 5. mounts that would let a box out
    code, out, err = box("true", "--rw", src)
    report("a read-write mount of the walls installation is refused with Slurm access", code != 0 and "Slurm access" in err,
           err[-300:])
    inside = os.path.join(proj, "tmp-in-box")
    os.makedirs(inside, exist_ok=True)
    code, out, err = box("ls -d /walls/slurm* >/dev/null 2>&1; echo started; env | grep -c '^WALLS_SLURM' ",
                         env={**os.environ, "TMPDIR": inside, "XDG_RUNTIME_DIR": inside})
    left = [n for n in os.listdir(inside)]
    report("with TMPDIR and XDG_RUNTIME_DIR inside the walled folder, the broker's folder is not put there (or the "
           "start is refused)", not left and (code != 0 or "started" in out), f"exit {code}; in the folder: {left}; {err[-300:]}")

    # 6. a --wait client that also sends bytes, and a job whose shell start file leaves a process behind
    code, out, err = box("yes | head -c 200000 | sbatch --wait --wrap 'sleep 10; echo waited'; echo rc=$?")
    report("sbatch --wait with input piped into it waits for the job and returns its exit code", "rc=0" in out, out + err[-300:])
    rc_file = os.path.join(home, "homes", scratch_name(proj), ".bashrc")
    os.makedirs(os.path.dirname(rc_file), exist_ok=True)
    had = open(rc_file).read() if os.path.exists(rc_file) else None
    with open(rc_file, "a") as fh:
        fh.write("\n( sleep 120 & ) # test: a process that keeps the job's output open\n")
    try:
        code, out, err = box("timeout 100 sbatch --wait --wrap 'echo quick'; echo rc=$?")
    finally:
        if had is None:
            os.unlink(rc_file)
        else:
            with open(rc_file, "w") as fh:
                fh.write(had)
    report("a job whose shell start file leaves a process holding its log open still ends, and --wait returns",
           "rc=0" in out, out + err[-300:])
finally:
    left = test_ids()
    if left:
        subprocess.run(["scancel", *left])
        print("cancelled at the end:", left)
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
