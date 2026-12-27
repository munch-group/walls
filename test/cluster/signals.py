#!/usr/bin/env python3
"""Signals from a box that shares the host's processes (plan step B3, first part).

    python test/cluster/signals.py DIR [CASE ...]     # on the front end

DIR is a fresh folder made by ``setup.sh``.  The box runs with
``--no-private-pid`` and ``slurm.allow_shared_pid``, so a program in it can
signal walls and the Slurm commands the broker runs.  ``slurm.bin_dir`` is a
folder of stand-ins that call the real commands and, when the box asks for
it, stop at one moment and write their process number where the box reads
it.  The box then sends KILL or STOP to that process, or to walls.

After each case the script prints what the box's command answered, what
Slurm has, what the ledger holds and what a next submission does, and
cancels the test jobs by id.  Jobs are submitted held (the stand-in adds
``--hold``), ledger numbers start at 970000, account ``xy-drive``, at most
two test jobs are live at once.  A STOP case takes two minutes: that is the
broker's time limit for a command.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time

BASE = 970000
directory = os.path.realpath(sys.argv[1])
only = sys.argv[2:]
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
home = os.path.join(directory, "wallshome")
ctl = os.path.join(proj, "ctl")
bindir = os.path.join(directory, "bin")
ledger = os.path.join(home, "slurm")

STAND_IN = r"""#!/bin/bash
# Stand-in for {name}: the real command, with a stop at one moment when asked.
ctl={ctl}
pause() {{   # $1: the moment.  Taken once; waits without a child process.
    mv "$ctl/pause-$1" "$ctl/taken-$1" 2>/dev/null || [ -e "$ctl/always-$1" ] || return 0
    exec 3<>"$ctl/fifo"
    echo $$ > "$ctl/at.tmp" && mv "$ctl/at.tmp" "$ctl/at"
    read -t ${{PAUSE:-600}} -u 3
}}
case "{name} $*" in
    "squeue "*"%l|%C|%D|%m"*) pause squeue-readback ;;
    "squeue "*--me*) pause squeue-count ;;
    "scancel "*) pause scancel ;;
esac
if [ {name} = sbatch ]; then
    out=$({real} --hold "$@"); rc=$?
    echo "$out" >> {directory}/submitted
    pause sbatch-after
    [ -n "$out" ] && echo "$out"
    exit $rc
fi
exec {real} "$@"
"""

IN_BOX = r"""
sig=$1; target=$2; moment=$3; shift 3
mkdir -p ctl; rm -f ctl/at
case "$moment" in none) ;; always-*) touch ctl/$moment ;; *) touch ctl/pause-$moment ;; esac
"$@" > cmd.out 2> cmd.err &
client=$!
if [ "$target" = walls ]; then
    [ "$moment" = none ] || for i in $(seq 150); do [ -s ctl/at ] && break; sleep 0.2; done
    pid=$(cat ctl/wallspid)
else
    for i in $(seq 150); do [ -s ctl/at ] && break; sleep 0.2; done
    pid=$(cat ctl/at 2>/dev/null)
fi
if [ -n "$pid" ]; then kill -$sig $pid; echo "box: sent $sig to the $target process, kill said $?"
else echo "box: the moment was never reached"; fi
wait $client; echo "box: the command ended with $?"
echo "box: its output: $(tr '\n' ' ' < cmd.out | cut -c1-200)"
echo "box: its messages: $(tr '\n' ' ' < cmd.err | cut -c1-400)"
"""


def setup() -> None:
    os.makedirs(bindir, exist_ok=True)
    os.makedirs(ctl, exist_ok=True)
    for name in ("sbatch", "squeue", "scancel", "sacct", "sinfo", "scontrol"):
        path = os.path.join(bindir, name)
        with open(path, "w") as fh:
            fh.write(STAND_IN.format(name=name, ctl=ctl, real="/usr/bin/" + name, directory=directory))
        os.chmod(path, 0o755)
    fifo = os.path.join(ctl, "fifo")
    if not os.path.exists(fifo):
        os.mkfifo(fifo)
    with open(os.path.join(home, "config.toml")) as fh:
        if "[slurm]" not in fh.read():
            with open(os.path.join(home, "config.toml"), "a") as out:
                out.write(f'\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\n'
                          f'allow_shared_pid = true\nbin_dir = "{bindir}"\n')
    os.makedirs(ledger, exist_ok=True)
    number = os.path.join(ledger, "last-job-number")
    if not os.path.exists(number):
        with open(number, "w") as fh:
            fh.write(f"{BASE}\n")
    with open(os.path.join(proj, "job.sh"), "w") as fh:
        fh.write("#!/bin/bash\necho ran\n")
    with open(os.path.join(proj, "case.sh"), "w") as fh:
        fh.write(IN_BOX)


def test_jobs() -> list:
    """The live jobs of this run: ``(id, state, comment)``, picked by their ledger number."""
    out = subprocess.run(["/usr/bin/squeue", "--me", "-h", "-o", "%i|%T|%k"], capture_output=True, text=True).stdout
    jobs = []
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) == 3 and parts[2].startswith("walls:") and parts[2][6:].isdigit() \
                and BASE <= int(parts[2][6:]) < BASE + 10000:
            jobs.append(tuple(parts))
    return jobs


def ledger_state() -> str:
    lines = []
    jobs = os.path.join(ledger, "jobs")
    for name in sorted(os.listdir(jobs)) if os.path.isdir(jobs) else []:
        files = sorted(f for f in os.listdir(os.path.join(jobs, name)) if f in ("jobid", "claim", "abandoned")
                       or f.startswith(("claim", "started")))
        lines.append(f"jobs/{name}: {' '.join(files) or 'no id, no claim'}")
    return "; ".join(lines) or "no job folder"


def left_processes() -> list:
    """Processes of this user whose command line or working folder names DIR: ``(pid, name)``."""
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().decode("utf-8", "replace")
            cwd = os.readlink(f"/proc/{pid}/cwd")
            with open(f"/proc/{pid}/comm") as fh:
                comm = fh.read().strip()
        except OSError:
            continue
        if (directory in cmd or cwd.startswith(directory)) and "signals.py" not in cmd:
            found.append((int(pid), comm))
    return found


def box(*args: str, wait: float = 400) -> subprocess.Popen:
    proc = subprocess.Popen([w, "run", "--no-private-pid", "--no-host-path", "--", "bash", "case.sh", *args], cwd=proj,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with open(os.path.join(ctl, "wallspid.tmp"), "w") as fh:
        fh.write(str(proc.pid))
    os.replace(os.path.join(ctl, "wallspid.tmp"), os.path.join(ctl, "wallspid"))
    return proc


def finish(proc: subprocess.Popen, wait: float = 400) -> str:
    try:
        out, _ = proc.communicate(timeout=wait)
        return out + f"walls ended with {proc.returncode}\n"
    except subprocess.TimeoutExpired:
        return f"walls (pid {proc.pid}) had not ended after {wait:.0f} s\n"


def show(text: str) -> None:
    for line in text.strip().splitlines():
        if line.startswith(("box:", "walls", "sbatch", "scancel", "squeue", "Submitted")) or line[:1].isdigit():
            print("    " + line[:500])


def clean_up() -> None:
    """End what the case left: processes by recorded number, jobs by id."""
    for pid, comm in left_processes():
        print(f"    left behind: {comm} (pid {pid}); ended by the script")
        for sig in (signal.SIGCONT, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    ids = [j[0] for j in test_jobs()]
    if ids:
        subprocess.run(["/usr/bin/scancel", *ids])
    for name in os.listdir(ctl):
        if name.startswith(("pause-", "taken-", "at", "always-")):
            os.unlink(os.path.join(ctl, name))
    time.sleep(3)


def after(title: str) -> None:
    print(f"    Slurm has: {['%s %s %s' % j for j in test_jobs()] or 'no test job'}")
    print(f"    the ledger: {ledger_state()}")
    print(f"    processes left: {[c for _, c in left_processes()] or 'none'}")


def follow_up() -> None:
    """What the next box and its next submission do with what the case left."""
    out = finish(box("CONT", "none-target", "none", "sbatch", "--parsable", "job.sh"))
    show(out.replace("box: the moment was never reached\n", ""))
    print(f"    after the next submission, Slurm has: {['%s %s %s' % j for j in test_jobs()] or 'no test job'}")
    print(f"    the ledger: {ledger_state()}")


CASES = {
    "count-kill": ("KILL", "child", "squeue-count", ["sbatch", "--parsable", "job.sh"]),
    "count-stop": ("STOP", "child", "squeue-count", ["sbatch", "--parsable", "job.sh"]),
    "sbatch-kill": ("KILL", "child", "sbatch-after", ["sbatch", "--parsable", "job.sh"]),
    "sbatch-stop": ("STOP", "child", "sbatch-after", ["sbatch", "--parsable", "job.sh"]),
    "readback-kill": ("KILL", "child", "squeue-readback", ["sbatch", "--parsable", "job.sh"]),
    "readback-stop": ("STOP", "child", "squeue-readback", ["sbatch", "--parsable", "job.sh"]),
    # every try of the read-back is held up, not the first alone
    "readback-stop-all": ("STOP", "child", "always-squeue-readback", ["sbatch", "--parsable", "job.sh"]),
    "walls-kill-idle": ("KILL", "walls", "none", ["sleep", "20"]),
    "walls-kill-sbatch": ("KILL", "walls", "sbatch-after", ["sbatch", "--parsable", "job.sh"]),
}


def run_case(name: str) -> None:
    sig, target, moment, command = CASES[name]
    print(f"\n== {name}: {sig} to {'walls' if target == 'walls' else 'the stand-in'}"
          f"{'' if moment == 'none' else ' at ' + moment}")
    os.environ["PAUSE"] = "40" if target == "walls" else "600"
    proc = box(sig, target, moment, *command)
    show(finish(proc, 60 if target == "walls" else 400))
    if target == "walls":
        time.sleep(45)      # the stand-in's own wait ends, and the box's command gives up or goes on
    after(name)
    if target == "walls":
        clean_left = left_processes()
        for pid, comm in clean_left:
            for s in (signal.SIGCONT, signal.SIGKILL):
                try:
                    os.kill(pid, s)
                except OSError:
                    pass
        print(f"    ended by the script: {[c for _, c in clean_left] or 'nothing'}")
    follow_up()
    release_orphans()
    clean_up()


def release_orphans() -> None:
    """Let a job run that Slurm has and the ledger has no folder for; print how it ended."""
    jobs = os.path.join(ledger, "jobs")
    for job_id, _, comment in test_jobs():
        if os.path.isdir(os.path.join(jobs, comment[6:])):
            continue
        subprocess.run(["/usr/bin/scontrol", "release", job_id])
        for _ in range(60):
            time.sleep(5)
            if not any(j[0] == job_id for j in test_jobs()):
                break
        time.sleep(10)
        state = subprocess.run(["/usr/bin/sacct", "-n", "-X", "-j", job_id, "-o", "state,exitcode"],
                               capture_output=True, text=True).stdout.split()
        print(f"    job {job_id} ({comment}), which has no folder in the ledger, was released: {' '.join(state)}")


def scancel_case(sig: str) -> None:
    print(f"\n== scancel-{sig.lower()}: {sig} to the stand-in for scancel")
    script = ("id=$(sbatch --parsable job.sh) || exit 1; echo \"box: submitted $id\"; "
              f"bash case.sh {sig} child scancel scancel $id")
    proc = subprocess.Popen([w, "run", "--no-private-pid", "--no-host-path", "--", "bash", "-c", script], cwd=proj,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    show(finish(proc))
    after("scancel")
    clean_up()


def stop_then_term() -> None:
    print("\n== walls-stop-term: STOP to walls from the box, then TERM from the host")
    proc = box("STOP", "walls", "none", "sbatch", "--parsable", "job.sh")
    time.sleep(30)
    print(f"    30 s after STOP: walls {'still there' if proc.poll() is None else 'ended'}; "
          f"Slurm has {len(test_jobs())} test job(s); processes: {[c for _, c in left_processes()]}")
    os.kill(proc.pid, signal.SIGTERM)
    time.sleep(20)
    print(f"    20 s after TERM: walls {'still there' if proc.poll() is None else 'ended'}; "
          f"processes: {[c for _, c in left_processes()]}")
    os.kill(proc.pid, signal.SIGCONT)
    show(finish(proc, 60))
    after("stop-term")
    clean_up()


if __name__ == "__main__":
    if shutil.which("apptainer") is None:
        sys.exit("apptainer is not on PATH")
    setup()
    before = test_jobs()
    assert not before, f"test jobs of an earlier run are live: {before}"
    names = only or [*CASES, "scancel-kill", "scancel-stop", "walls-stop-term"]
    try:
        for name in names:
            if name in CASES:
                run_case(name)
            elif name.startswith("scancel-"):
                scancel_case(name.split("-")[1].upper())
            elif name == "walls-stop-term":
                stop_then_term()
    finally:
        clean_up()
        print(f"\nat the end: Slurm has {test_jobs() or 'no test job'}; processes {left_processes() or 'none'}")
