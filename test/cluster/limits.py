#!/usr/bin/env python3
"""The Slurm limits in real boxes against real Slurm (plan step B1).

    srun -t 60 ... python test/cluster/limits.py DIR [CASE ...]     # on a compute node
    srun -t 11:00:00 ... python test/cluster/limits.py DIR midnight  # a box across midnight UTC

DIR is a fresh folder made by ``setup.sh``.  ``slurm.bin_dir`` is a folder
of stand-ins that call the real commands; files in ``DIR/ctl`` (outside
every wall) make them wait, fail or ask for more than allowed.  Jobs are
submitted held unless a case needs one to run.  Ledger numbers from
960000, account ``xy-drive``; what is left is cancelled by id at the end.

Cases: folders (two walled folders with different limits), ahead (the
stored day ahead of the clock), nine (nine connections at once), noexec
(``sbatch`` cannot be started), nofolder (the job folder cannot be
written), longer (the read-back stops a job that got a longer time limit),
squeue (``squeue`` failing under ``sbatch --wait``), het (a held
heterogeneous job from outside any box), died (the broker killed after an
``sbatch`` request was sent), lock (the full lock wait, seven minutes, with
walls stopped while it holds the lock), mixed OLD_SRC (walls 0.3.4 and this
version on one ledger at once; give the old ``src`` folder after the word).
"""

from __future__ import annotations

import datetime
import json
import os
import signal
import subprocess
import sys
import time

BASE = 960000
directory = os.path.realpath(sys.argv[1])
cases = sys.argv[2:] or ["folders", "ahead", "nine", "noexec", "nofolder", "longer", "squeue", "het", "died", "lock"]
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
proj2 = os.path.join(directory, "proj2")
ctl = os.path.join(directory, "ctl")
bindir = os.path.join(directory, "bin")
ledger = os.path.join(home, "slurm")
w = os.path.join(directory, "w")
results = []
outside_jobs = []

STAND_IN = r"""#!/bin/bash
# Stand-in for {name}: the real command; files in {ctl} change what it does.
ctl={ctl}
if [ {name} = squeue ]; then
    [ -e $ctl/squeue-slow ] && sleep 6
    [ -e $ctl/squeue-fails ] && {{ echo "squeue: stand-in failure" >&2; exit 1; }}
fi
if [ {name} = sbatch ]; then
    args=()                       # options go before walls' own script, which comes last
    [ -e $ctl/run ] || args+=(--hold)
    for a in "$@"; do
        case "$a" in --time=*) [ -e $ctl/longer ] && a=--time=00:30:00 ;; esac
        args+=("$a")
    done
    out=$({real} "${{args[@]}}"); rc=$?
    echo $$ > $ctl/sbatch-done
    while [ -e $ctl/wait-after-sbatch ]; do sleep 0.5; done
    [ -n "$out" ] && echo "$out"
    exit $rc
fi
exec {real} "$@"
"""


def setup() -> None:
    for folder in (bindir, ctl, proj2, ledger):
        os.makedirs(folder, exist_ok=True)
    for name in ("sbatch", "squeue", "scancel", "sacct", "sinfo", "scontrol"):
        path = os.path.join(bindir, name)
        with open(path, "w") as fh:
            fh.write(STAND_IN.format(name=name, ctl=ctl, real="/usr/bin/" + name))
        os.chmod(path, 0o755)
    with open(os.path.join(home, "config.toml")) as fh:
        text = fh.read()
    if "[slurm]" not in text:
        with open(os.path.join(home, "config.toml"), "a") as fh:
            fh.write(f'\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\n'
                     # the owner's own jobs from boxes count toward the cap for all boxes: out of the way
                     'user_max_jobs = 200\n'
                     + ("" if "mixed" in cases else f'bin_dir = "{bindir}"\n'))
    number = os.path.join(ledger, "last-job-number")
    if not os.path.exists(number):
        with open(number, "w") as fh:
            fh.write(f"{BASE}\n")


def flag(name: str, on: bool = True) -> None:
    path = os.path.join(ctl, name)
    if on:
        open(path, "w").close()
    elif os.path.exists(path):
        os.unlink(path)


def walls(*args, cwd=proj, env=None, timeout=1500):
    r = subprocess.run([w, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, errors="replace", timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def box(script, cwd=proj, env=None, timeout=1500):
    return walls("run", "--no-host-path", "--", "bash", "-c", script, cwd=cwd, env=env, timeout=timeout)


def start_box(script, cwd=proj):
    return subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", script], cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


def test_jobs() -> list:
    """The ids of this run's jobs in the queue: by their ``walls:96....`` comment."""
    out = subprocess.run(["squeue", "--me", "-h", "-o", "%A|%k"], capture_output=True, text=True).stdout
    return sorted({line.split("|")[0] for line in out.splitlines()
                   if line.split("|")[-1].startswith("walls:96") and len(line.split("|")[-1]) == 12})


def clean_up() -> list:
    for name in os.listdir(ctl):
        os.unlink(os.path.join(ctl, name))
    left = test_jobs() + outside_jobs
    if left:
        subprocess.run(["scancel", *left], capture_output=True)
        del outside_jobs[:]
        time.sleep(8)
    return left


SUBMIT = "sbatch --parsable --wrap 'sleep 30' >/dev/null 2>>err.txt; echo -n \"$? \""


def case_folders():
    walls("config", "set", "slurm.max_jobs", "1", cwd=proj)
    walls("config", "set", "slurm.max_jobs", "2", cwd=proj2)
    first = start_box(f": > err.txt; for i in 1 2; do {SUBMIT}; done; echo; walls-limits 2>&1 | head -12", cwd=proj)
    second = start_box(f": > err.txt; for i in 1 2 3; do {SUBMIT}; done; echo; walls-limits 2>&1 | head -12", cwd=proj2)
    out1, _ = first.communicate(timeout=900)
    out2, _ = second.communicate(timeout=900)
    codes1, codes2 = out1.split("\n")[0].split(), out2.split("\n")[0].split()
    live = len(test_jobs())
    report("two walled folders side by side, max_jobs 1 and 2: one and two jobs taken, the next refused in each",
           codes1[:1] == ["0"] and codes1[1:2] != ["0"] and codes2[:2] == ["0", "0"] and codes2[2:3] != ["0"] and live == 3,
           f"folder one: {out1}\nfolder two: {out2}\nlive test jobs: {live}\n"
           + open(os.path.join(proj2, "err.txt")).read()[-300:])
    walls("config", "set", "slurm.max_jobs", "4", cwd=proj)
    walls("config", "set", "slurm.max_jobs", "4", cwd=proj2)


def case_ahead():
    path = os.path.join(ledger, "submissions.json")
    code, out, err = box(f": > err.txt; {SUBMIT}")
    with open(path) as fh:
        data = json.load(fh)
    tomorrow = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    before = dict(data)
    data.update(date=tomorrow, count=19, total=19)
    with open(path, "w") as fh:
        json.dump(data, fh)
    code, out, err = box(f": > err.txt; {SUBMIT} {SUBMIT} echo; cat err.txt; walls-limits 2>&1 | head -12")
    codes = out.split("\n")[0].split()
    with open(path) as fh:
        after = json.load(fh)
    report("the stored day ahead of the clock (19 of 20 counted for tomorrow): the count is kept, one more is taken, "
           "the next refused", codes[:1] == ["0"] and codes[1:2] != ["0"] and after.get("date") == tomorrow,
           f"{out}\nfile now: {after}")
    with open(path, "w") as fh:
        json.dump({**before, "date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")}, fh)


def case_nine():
    flag("squeue-slow")
    code, out, err = box("for i in $(seq 9); do (squeue --me -h >/dev/null 2>out.$i; echo $? > rc.$i) & done; wait; "
                         "cat rc.? | sort | uniq -c | tr '\\n' ' '; echo; cat out.? | sort | uniq -c | cut -c1-300")
    flag("squeue-slow", False)
    counts = out.split("\n")[0]
    report("nine requests at once to a broker that takes eight: each gets an answer or a plain refusal, none hangs",
           code == 0 and sum(int(x) for x in counts.split()[0::2]) == 9, out + err[-300:])


def case_noexec():
    path = os.path.join(bindir, "sbatch")
    before = len(os.listdir(os.path.join(ledger, "jobs"))) if os.path.isdir(os.path.join(ledger, "jobs")) else 0
    os.chmod(path, 0o644)
    try:
        code, out, err = box(f": > err.txt; {SUBMIT} echo; cat err.txt")
    finally:
        os.chmod(path, 0o755)
    after = len(os.listdir(os.path.join(ledger, "jobs")))
    report("sbatch that cannot be started: refused, and no job folder is left", out.split()[:1] != ["0"] and after == before,
           f"{out}\njob folders before {before}, after {after}")


def case_nofolder():
    jobs = os.path.join(ledger, "jobs")
    os.makedirs(jobs, exist_ok=True)
    mode = os.stat(jobs).st_mode & 0o777
    live = len(test_jobs())
    os.chmod(jobs, 0o500)
    try:
        code, out, err = box(f": > err.txt; {SUBMIT} echo; cat err.txt")
    finally:
        os.chmod(jobs, mode)
    report("the job folder cannot be written: a refusal (not an internal error), and Slurm got nothing",
           out.split()[:1] == ["75"] and len(test_jobs()) == live, out)


def case_longer():
    live = set(test_jobs())
    flag("longer")
    code, out, err = box(f": > err.txt; {SUBMIT} echo; cat err.txt")
    flag("longer", False)
    time.sleep(10)
    new = set(test_jobs()) - live
    report("a job that Slurm gave a longer time limit than allowed: the read-back cancels it and the box is told",
           out.split()[:1] != ["0"] and not new, f"{out}\nnew test jobs left: {sorted(new)}")


def case_squeue():
    flag("run")
    proc = start_box("sbatch --wait --wrap 'sleep 150; echo done-in-job' > wait.out 2> wait.err; echo rc=$?; "
                     "tail -c 600 wait.err")
    time.sleep(45)
    flag("squeue-fails")
    time.sleep(120)
    flag("squeue-fails", False)
    out, err = proc.communicate(timeout=900)
    flag("run", False)
    report("squeue failing for two minutes under sbatch --wait: the wait goes on and returns the job's exit code",
           "rc=0" in out, out + err[-300:])


def case_het():
    r = subprocess.run(["sbatch", "--parsable", "--hold", "-A", "xy-drive", "-t", "1", "--mem", "100m", "-J", "walls-test-het",
                        "-o", "/dev/null", "-n1", ":", "-n1", "--wrap", "true"], capture_output=True, text=True, cwd=directory)
    job = r.stdout.strip().split(";")[0]
    if r.returncode != 0 or not job:
        report("a held heterogeneous job could not be submitted from outside", False, r.stderr[-300:])
        return
    outside_jobs.append(job)
    code, out, err = box(f": > err.txt; walls-limits 2>&1 | head -12; {SUBMIT} echo; cat err.txt; squeue --me -h | wc -l")
    report("with a held heterogeneous job of yours in the queue (two parts), a box still counts and submits",
           "\n0 " in "\n" + out or out.split("\n")[-3:-2] == ["0 "] or " 0 " in " " + out.replace("\n", " ") + " ", out + err[-300:])


def case_died():
    flag("wait-after-sbatch")
    done = os.path.join(ctl, "sbatch-done")
    proc = start_box("sbatch --parsable --wrap 'sleep 30' > died.out 2> died.err; echo $? > died.rc")
    for _ in range(300):
        if os.path.exists(done):
            break
        time.sleep(0.2)
    reached = os.path.exists(done)
    os.kill(proc.pid, signal.SIGKILL)               # walls, and its broker with it
    proc.wait()
    time.sleep(3)
    rc_file = os.path.join(proj, "died.rc")
    rc = open(rc_file).read().strip() if os.path.exists(rc_file) else "(not written)"
    said = open(os.path.join(proj, "died.err")).read()[-300:] if os.path.exists(os.path.join(proj, "died.err")) else ""
    flag("wait-after-sbatch", False)
    time.sleep(12)
    report("walls killed after sbatch took the job and before the answer: the client exits 74 and says the job may exist",
           reached and rc == "74", f"exit {rc}; {said}; live test jobs: {test_jobs()}")
    code, out, err = box("walls-limits 2>&1 | head -8")
    print("       the next box's walls-limits: " + out.replace("\n", " | ")[:500], flush=True)


def case_lock():
    flag("wait-after-sbatch")
    done = os.path.join(ctl, "sbatch-done")
    holder = start_box("sbatch --parsable --wrap 'sleep 30'; echo holder-rc=$?")
    for _ in range(300):
        if os.path.exists(done):
            break
        time.sleep(0.2)
    os.kill(holder.pid, signal.SIGSTOP)             # walls stopped while its broker holds the lock
    began = time.time()
    code, out, err = box(f": > err.txt; {SUBMIT} echo; cat err.txt", cwd=proj2, timeout=900)
    took = time.time() - began
    # The stand-in sbatch ends first, as a real sbatch has long done: walls, stopped for longer than it
    # waits for a command, then finds the command finished.  Continued while the stand-in still waits,
    # walls takes it for an sbatch that did not answer and gives the job up, which is right too.
    flag("wait-after-sbatch", False)
    time.sleep(3)
    os.kill(holder.pid, signal.SIGCONT)
    hout, herr = holder.communicate(timeout=600)
    report(f"the lock held by a stopped walls: a second box waits the full time ({took:.0f} s) and is refused; "
           "the first goes on when continued", out.split()[:1] != ["0"] and 400 <= took <= 520 and "holder-rc=0" in hout,
           f"{out}\nthe holder: {hout.strip()} {herr[-200:]}")


def case_mixed():
    old_src = os.path.realpath(sys.argv[sys.argv.index("mixed") + 1])
    old_env = {**os.environ, "WALLS_SRC": old_src}
    script = f": > err-$1.txt; for i in 1 2; do {SUBMIT.replace('err.txt', 'err-$1.txt')}; sleep 1; done; echo"
    old = subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", script, "x", "old"], cwd=proj, env=old_env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    new = subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", script, "x", "new"], cwd=proj2,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out_old, err_old = old.communicate(timeout=900)
    out_new, err_new = new.communicate(timeout=900)
    with open(os.path.join(ledger, "submissions.json")) as fh:
        counts = json.load(fh)
    live = len(test_jobs())
    numbers = sorted(os.listdir(os.path.join(ledger, "jobs")))
    report("walls 0.3.4 and this version on one ledger at once, two submissions each: four jobs, four ledger numbers, "
           "a count of four", out_old.split() == ["0"] * 2 and out_new.split() == ["0"] * 2 and live == 4
           and len(numbers) == 4 and counts.get("total", counts.get("count")) == 4,
           f"old: {out_old.strip()} {err_old[-200:]}\nnew: {out_new.strip()} {err_new[-200:]}\n"
           f"live {live}, numbers {numbers}, file {counts}")
    code, out, err = box("walls-limits 2>&1 | head -12", cwd=proj2)
    print("       walls-limits in the new version's box: " + out.replace("\n", " | ")[:600], flush=True)


def case_midnight():
    now = datetime.datetime.now(datetime.timezone.utc)
    nxt = (now + datetime.timedelta(days=1)).replace(hour=0, minute=3, second=0, microsecond=0)
    wait = int((nxt - now).total_seconds())
    print(f"       the box sleeps {wait} s, to {nxt:%Y-%m-%d %H:%M} UTC", flush=True)
    code, out, err = box(f": > err.txt; {SUBMIT} echo; date -u +%F; walls-limits 2>&1 | head -12; "
                         f"echo ----; sleep {wait}; date -u +%F; walls-limits 2>&1 | head -12; {SUBMIT} echo; cat err.txt",
                         timeout=wait + 1200)
    with open(os.path.join(ledger, "submissions.json")) as fh:
        counts = json.load(fh)
    report("a box across midnight UTC: the day's count starts again and a submission is counted for the new day",
           counts.get("date") == nxt.strftime("%Y-%m-%d") and counts.get("total") == 1, f"{out}\nfile: {counts}")


if __name__ == "__main__":
    print(f"host {os.uname().nodename.split('.')[0]}, cases: {' '.join(cases)}", flush=True)
    setup()
    try:
        for name in cases:
            if "case_" + name not in globals():
                continue                       # the argument of 'mixed'
            try:
                globals()["case_" + name]()
            except Exception as exc:  # one case must not hide the others
                report(f"case {name} stopped", False, repr(exc))
            left = clean_up()
            print(f"       cancelled after the case: {len(left)} job(s)", flush=True)
    finally:
        clean_up()
    print("RESULT:", "holds" if results and all(results) else "FAILS")
    sys.exit(0 if results and all(results) else 1)
