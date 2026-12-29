#!/usr/bin/env python3
"""What plan steps C2 to C6 left untried, in real boxes (plan step B9).

    srun -t 60 ... python test/cluster/untried.py DIR [PART ...]     # on a compute node
    python test/cluster/untried.py DIR srunpty                       # on the front end

DIR is a fresh folder made by ``setup.sh``.  Parts: pty (a box in the
background of a script's pseudo-terminal, and a box with Slurm access
started from one), changed (a mount turned into a link between ``sbatch``
and the job's start), bind (``APPTAINER_BIND`` set when a box submits),
comma (``shell.env_pass`` with a comma in the value), build (a definition
that builds to its end, and ``--allow-box-file`` through a pseudo-terminal),
srunpty (``srun --pty walls run``; one short interactive job).  Test jobs: four
short ones, ledger numbers from 950000, account ``xy-drive``; what is left
is cancelled by id at the end.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time

directory = os.path.realpath(sys.argv[1])
parts = sys.argv[2:] or ["pty", "changed", "bind", "comma", "build"]
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
ledger = os.path.join(home, "slurm")
results = []


def walls(*args, env=None, timeout=1800):
    r = subprocess.run([w, *args], cwd=proj, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, errors="replace", timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def box(script, *options, env=None):
    return walls("run", "--no-host-path", *options, "--", "bash", "-c", script, env=env)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-700:], flush=True)


def on_pty(argv, typed=(), seconds=120, cwd=proj, env=None):
    """Run *argv* with a pseudo-terminal as its terminal; type *typed* when it is quiet."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(cwd)
        os.execvpe(argv[0], argv, env or os.environ)
    shown, typed, last, deadline = b"", list(typed), time.time(), time.time() + seconds
    while time.time() < deadline:
        ready, _, _ = select.select([fd], [], [], 1)
        if ready:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            shown += data
            last = time.time()
        elif typed and time.time() - last > 4:
            os.write(fd, typed.pop(0))
            last = time.time()
    else:
        os.kill(pid, 15)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), shown.decode("utf-8", "replace")


def slurm_on():
    if os.path.exists(os.path.join(ledger, "last-job-number")):
        return
    with open(os.path.join(home, "config.toml"), "a") as fh:
        fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
    os.makedirs(ledger, exist_ok=True)
    with open(os.path.join(ledger, "last-job-number"), "w") as fh:
        fh.write("950000\n")


def test_ids():
    out = subprocess.run(["squeue", "--me", "-h", "-o", "%A|%k"], capture_output=True, text=True).stdout
    return sorted({line.split("|")[0] for line in out.splitlines()
                   if line.split("|")[-1].startswith("walls:95") and len(line.split("|")[-1]) == 12})


def wait_gone(job, tries=90):
    for _ in range(tries):
        if not subprocess.run(["squeue", "-h", "-j", job], capture_output=True, text=True).stdout.strip():
            return
        time.sleep(5)


def part_pty():
    code, shown = on_pty(["bash", "-c", f"{w} run --no-host-path -- bash -c 'sleep 2; echo from-the-background' & "
                                         "wait $!; echo waited=$?"])
    report("'walls run -- cmd &' from a script on a pseudo-terminal runs to its end and is not stopped",
           "from-the-background" in shown and "waited=0" in shown, shown[-300:])
    slurm_on()
    code, shown = on_pty([w, "run", "--no-host-path"], typed=[b"sbatch --parsable --wrap 'echo x' | sed 's/^/job=/'; squeue --me -h | wc -l | sed 's/^/lines=/'\n",
                                                      b"exit\n"], seconds=240)
    report("a box with Slurm access started from a pseudo-terminal: sbatch and squeue answer, exit ends it",
           code == 0 and "job=" in shown and "lines=" in shown, shown[-400:])


def part_changed():
    slurm_on()
    extra = os.path.join(directory, "extra")
    os.makedirs(extra, exist_ok=True)
    with open(os.path.join(extra, "data.txt"), "w") as fh:
        fh.write("data\n")
    secret = os.path.join(directory, "secret")
    os.makedirs(secret, exist_ok=True)
    with open(os.path.join(secret, "s.txt"), "w") as fh:
        fh.write("the-secret\n")
    code, out, err = box("a=$(sbatch --parsable --wrap 'sleep 400') || exit 1; "
                         f"b=$(sbatch --parsable -o changed-out.txt --dependency=afterany:$a --wrap 'cat {extra}/*') "
                         "|| exit 1; echo ids $a $b", "--ro", extra)
    words = out.split()
    if "ids" not in words:
        report("a mount turned into a link before the job starts: could not submit", False, out + err[-400:])
        return
    first, second = words[words.index("ids") + 1:][:2]
    os.rename(extra, extra + ".was")
    os.symlink(secret, extra)                       # what a box could do to a folder inside its wall
    subprocess.run(["scancel", first])
    wait_gone(second)
    time.sleep(20)
    result = os.path.join(proj, "changed-out.txt")
    text = open(result).read() if os.path.exists(result) else ""
    logs = ""
    jobs = os.path.join(ledger, "jobs")
    for number in sorted(os.listdir(jobs)):
        path = os.path.join(jobs, number, f"wrapper-{second}.log")
        if os.path.exists(path):
            logs += open(path).read()
    state = subprocess.run(["sacct", "-n", "-X", "-P", "-j", second, "-o", "state,exitcode"],
                           capture_output=True, text=True).stdout.strip()
    report("a mount turned into a link between sbatch and the job's start: the job does not start and says why",
           "the-secret" not in text and "is now a link" in logs, f"{state}; output: {text[:100]!r}; log: {logs[-300:]}")
    os.unlink(extra)
    os.rename(extra + ".was", extra)


def part_bind():
    slurm_on()
    secret = os.path.join(directory, "secret2")
    os.makedirs(secret, exist_ok=True)
    with open(os.path.join(secret, "s.txt"), "w") as fh:
        fh.write("the-secret\n")
    env = {**os.environ, "APPTAINER_BIND": f"{secret}:/planted", "APPTAINERENV_PLANTED": "yes"}
    code, out, err = box("ls /planted 2>/dev/null | sed 's/^/box-sees:/'; echo box-var=${PLANTED:-none}; "
                         "sbatch --wait -o bind-out.txt --wrap 'ls /planted 2>/dev/null | sed s/^/job-sees:/; "
                         "echo job-var=${PLANTED:-none}'; sleep 15; cat bind-out.txt", env=env)
    report("APPTAINER_BIND and APPTAINERENV_ set when walls starts add nothing to the box or to its job",
           "sees:" not in out and "box-var=none" in out and "job-var=none" in out, out + err[-300:])


def part_comma():
    walls("config", "add", "shell.env_pass", "B9_VALUE", "--global")
    code, out, err = box("echo \"got=[$B9_VALUE]\"", env={**os.environ, "B9_VALUE": "one,two=three:/four five"})
    whole = "got=[one,two=three:/four five]" in out
    said = "got=[]" in out and "B9_VALUE" in err
    report("shell.env_pass: a value with a comma arrives whole, or is left out with a warning that names it",
           whole or said, out + " | " + err[-400:])


def part_build():
    tmp = os.environ.get("TMPDIR") or "/tmp"
    env = {**os.environ, "APPTAINER_TMPDIR": tmp, "APPTAINER_CACHEDIR": os.path.join(tmp, "walls-test-apptainer-cache")}
    outside = os.path.join(directory, "small.def")
    text = "Bootstrap: docker\nFrom: ubuntu:22.04\n\n%post\n    echo built-by-b9 > /built.txt\n"
    with open(outside, "w") as fh:
        fh.write(text)
    began = time.time()
    code, out, err = walls("image", "build", outside, "--name", "small", env=env, timeout=2400)
    if code != 0:
        code, out, err = walls("image", "build", outside, "--name", "small", "--fakeroot", env=env, timeout=2400)
    report(f"walls image build of a small definition outside every wall, to its end ({time.time() - began:.0f} s)",
           code == 0 and os.path.exists(os.path.join(home, "images", "small.sif")), (out + err)[-500:] if code else "")
    code, out, err = box("cat /built.txt", "--image", "small")
    report("a box of the built image", "built-by-b9" in out, out + err[-300:])
    inside = os.path.join(proj, "box.def")
    with open(inside, "w") as fh:
        fh.write("Bootstrap: docker\nFrom: ubuntu:22.04\n\n%post\n    echo from-a-box-file > /built.txt\n")
    code, shown = on_pty([w, "image", "build", inside, "--name", "boxfile", "--allow-box-file"],
                         typed=[b"y\n", b"yes\n"], seconds=1500, env=env)
    built = os.path.exists(os.path.join(home, "images", "boxfile.sif"))
    report("--allow-box-file through a pseudo-terminal: the file is shown, the question asked, the build runs to its end",
           "--- end ---" in shown and built, shown[-600:] if not built else "")


def part_srunpty():
    code, shown = on_pty(["srun", "-A", "xy-drive", "-t", "5", "--mem", "4g", "--pty", w, "run", "--no-host-path"],
                         typed=[b"echo node=$(hostname -s) marker-$((6*7)); tty\n", b"exit\n"], seconds=600)
    report("srun --pty walls from the front end: prompt, a typed command, a terminal in the box, exit",
           code == 0 and "marker-42" in shown and "not a tty" not in shown, shown[-400:])


if __name__ == "__main__":
    print(f"host {os.uname().nodename.split('.')[0]}, parts: {' '.join(parts)}", flush=True)
    try:
        for name in parts:
            try:
                globals()["part_" + name]()
            except Exception as exc:  # one part must not hide the others
                report(f"part {name} stopped", False, repr(exc))
    finally:
        # srunpty submits nothing: it leaves the jobs of a run beside it alone
        left = test_ids() if parts != ["srunpty"] else []
        if left:
            subprocess.run(["scancel", *left])
            print("cancelled at the end:", left)
    print("RESULT:", "holds" if results and all(results) else "FAILS")
    sys.exit(0 if results and all(results) else 1)
