#!/usr/bin/env python3
"""walls does not start a box from an installation a box can write (plan step C5).

    python test/cluster/selfinstall.py DIR [--no-private-pid]

DIR is a fresh folder made by ``setup.sh``.  A copy of walls' source is put
into a walled folder ("walls installed in the environment of project B"),
and walls is started from it in another folder.  Exit code 0 if all hold.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
flags = sys.argv[2:]
w = os.path.join(directory, "w")
proj, other = os.path.join(directory, "proj"), os.path.join(directory, "other")
python = os.environ.get("PYTHON", sys.executable)
src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")
wallshome = os.path.join(directory, "wallshome")
results = []


def run(argv, cwd=proj, **more):
    return subprocess.run(argv, cwd=cwd, env={**os.environ, "WALLS_HOME": wallshome, **more},
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail and not ok:
        print("       " + detail.strip().replace("\n", "\n       ")[:900])


os.makedirs(other, exist_ok=True)
copy = os.path.join(other, "env", "src")
if not os.path.isdir(copy):
    shutil.copytree(src, copy, ignore=shutil.ignore_patterns("__pycache__"))
box = [*flags, "--", "echo", "started"]

r = run([w, "run", *box], cwd=other)
report("walls installed outside starts a box in B (B is in the record from now on)",
       "started" in r.stdout, r.stderr)
r = run([w, "run", *box])
report("walls installed outside starts a box in A", "started" in r.stdout, r.stderr)

r = run([python, "-P", "-m", "walls", "run", *box], PYTHONPATH=copy)
report("walls from B's environment, started in A: refused",
       r.returncode != 0 and "started" not in r.stdout and "a folder a box can write to" in r.stderr, r.stdout + r.stderr)

r = run([python, "-P", "-m", "walls", "--version"], PYTHONPATH=copy)
report("... while a command that starts no box still runs from there", r.returncode == 0, r.stderr)

r = run([w, "run", "--rw", src, *box])
report("a read-write mount of walls' own source folder: refused",
       r.returncode != 0 and "started" not in r.stdout, r.stdout + r.stderr)

with open(os.path.join(proj, "click.py"), "w") as fh:
    fh.write("raise SystemExit('PLANTED CLICK RAN')\n")
r = run([python, "-m", "walls", "run", *box], PYTHONPATH=src)
report("python -m walls in A (the current folder is on the module path): refused before a planted click is imported",
       r.returncode == 2 and "PLANTED" not in r.stdout + r.stderr and "module path" in r.stderr, r.stdout + r.stderr)
os.unlink(os.path.join(proj, "click.py"))

r = run([w, "config", "set", "install.allow_writable", "true", "--global"])
r2 = run([python, "-P", "-m", "walls", "run", *box], PYTHONPATH=copy)
report("with install.allow_writable set, walls from B's environment starts a box",
       r.returncode == 0 and "started" in r2.stdout, r.stderr + r2.stderr)
run([w, "config", "unset", "install.allow_writable", "--global"])

print("all hold" if all(results) else "NOT all hold")
sys.exit(0 if all(results) else 1)
