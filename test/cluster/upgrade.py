#!/usr/bin/env python3
"""A job submitted by one walls version and started by another (plan steps B10 and B1).

    srun -t 30 ... python test/cluster/upgrade.py DIR OLD_SRC NEW_SRC     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  OLD_SRC and NEW_SRC are two
``src`` folders (``git archive TAG src | tar -x -C SOMEWHERE``).  The code
that boxes and jobs run is ``DIR/code/src``, a copy (a job's start script
holds the resolved path of the code that submitted it, so a link would not
do).  It is a copy of OLD_SRC while a box submits two jobs: a sleeper, and one that waits for the sleeper
(``--dependency=afterany``).  Then a copy of NEW_SRC is put at that path (the old one renamed aside), the
sleeper is cancelled, and the waiting job starts with the other version's
code and its own version's record.  Printed: how it ended and what its log
says.  Two test jobs, ledger numbers from 920000, account ``xy-drive``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

directory, old_src, new_src = (os.path.realpath(p) for p in sys.argv[1:4])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
code = os.path.join(directory, "code")
python = os.environ.get("PYTHON", sys.executable)
os.makedirs(code, exist_ok=True)
link = os.path.join(code, "src")


def point(target):
    """Put a copy of *target* at DIR/code/src; what was there is renamed aside."""
    import shutil
    fresh = f"{link}.{os.path.basename(os.path.dirname(target))}"
    shutil.copytree(target, fresh, ignore=shutil.ignore_patterns("__pycache__"))
    if os.path.lexists(link):
        os.rename(link, link + ".before")
    os.rename(fresh, link)


def walls(*args):
    env = {**os.environ, "WALLS_HOME": home, "PYTHONPATH": link}
    r = subprocess.run([python, "-P", "-m", "walls", *args], cwd=proj, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=900)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def state(job):
    out = subprocess.run(["sacct", "-n", "-X", "-P", "-j", job, "-o", "state,exitcode"], capture_output=True, text=True)
    return out.stdout.strip().replace("\n", " ")


ids = []
try:
    with open(os.path.join(home, "config.toml"), "a") as fh:
        fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:10:00"\nuser_max_jobs = 200\n')
    os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
    with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
        fh.write("920000\n")
    point(old_src)
    rc, out, err = walls("--version")
    print("submitting with:", out or err[-200:])
    rc, out, err = walls("run", "--no-host-path", "--", "bash", "-c",
                         "a=$(sbatch --parsable --wrap 'sleep 500') || exit 1; "
                         "b=$(sbatch --parsable -o second-out.txt --dependency=afterany:$a "
                         "--wrap 'echo ran-in-a-box; ls -d /walls 2>&1') || exit 1; echo ids $a $b")
    words = out.split()
    if rc != 0 or "ids" not in words:
        print("FAIL: the box could not submit:", out, err[-500:])
        sys.exit(1)
    ids = words[words.index("ids") + 1:][:2]
    first, second = ids
    spec = os.path.join(home, "slurm", "jobs", "920002", "spec.json")
    import json
    with open(spec) as fh:
        print("the waiting job's record has the keys:", " ".join(sorted(json.load(fh))))
    point(new_src)
    rc, out, err = walls("--version")
    print("now installed:", out or err[-200:])
    subprocess.run(["scancel", first])
    for _ in range(90):
        time.sleep(5)
        if not subprocess.run(["squeue", "-h", "-j", second], capture_output=True, text=True).stdout.strip():
            break
    time.sleep(20)
    print(f"the waiting job {second} ended: {state(second)}")
    result = os.path.join(proj, "second-out.txt")
    print("its output:", open(result).read().strip()[:300] if os.path.exists(result) else "(no output file)")
    folder = os.path.join(home, "slurm", "jobs", "920002")
    for name in sorted(os.listdir(folder)):
        if name.startswith("wrapper-"):
            print("its log from walls:", open(os.path.join(folder, name)).read().strip()[-700:] or "(empty)")
    print("files in its record:", " ".join(sorted(os.listdir(folder))))
    rc, out, err = walls("slurm", "jobs")
    print("'walls slurm jobs' with the version now installed:", "exit", rc, (out + " " + err)[-300:].replace("\n", " | "))
finally:
    live = [i for i in ids if subprocess.run(["squeue", "-h", "-j", i], capture_output=True, text=True).stdout.strip()]
    if live:
        subprocess.run(["scancel", *live])
