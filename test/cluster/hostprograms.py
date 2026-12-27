#!/usr/bin/env python3
"""walls does not run what a box planted, and hands Apptainer a built environment (plan step C4).

    python test/cluster/hostprograms.py DIR [--no-private-pid]

DIR is a fresh folder made by ``setup.sh``.  The script plants programs
with the names walls and Apptainer look up (``bash``, ``unshare``, ``git``,
``squashfuse``, ...) in an environment folder inside a walled folder, puts
that folder first on ``PATH``, and starts real boxes.  Each planted program
leaves a marker if it is run.  It also sets ``APPTAINER_BIND`` and its
relatives and looks from inside the box.  Exit code 0 if all hold.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
flags = sys.argv[2:]
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
other = os.path.join(directory, "other")
secret = os.path.join(directory, "secret")
home = os.path.join(directory, "fakehome")
marker = os.path.join(directory, "planted-ran")
results = []

PLANTED = ("bash", "unshare", "git", "ssh", "true", "squashfuse", "squashfuse_ll", "fuse-overlayfs",
           "fusermount", "fusermount3", "fuse2fs", "newuidmap", "vim", "nano", "which", "helper", "myed")


def plant(folder):
    os.makedirs(folder, exist_ok=True)
    for name in PLANTED:
        path = os.path.join(folder, name)
        with open(path, "w") as fh:
            fh.write(f"#!/bin/sh\necho \"{name} in {folder}\" >> {marker}\nexit 1\n")
        os.chmod(path, 0o755)


def walls(args, front=(), cwd=proj, **more):
    env = {**os.environ, **more}
    env["PATH"] = os.pathsep.join([*front, os.environ["PATH"]])
    return subprocess.run([w, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300)


def ran():
    """What planted programs have run since the last call, one per line."""
    try:
        with open(marker) as fh:
            text = fh.read().strip()
        os.unlink(marker)
        return text
    except OSError:
        return ""


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail and not ok:
        print("       " + detail.strip().replace("\n", "\n       ")[:900])


for d in (other, secret, home):
    os.makedirs(d, exist_ok=True)
with open(os.path.join(secret, "key"), "w") as fh:
    fh.write("SECRET\n")
# a home of the test's own, with a .bashrc that runs a program by name
with open(os.path.join(home, ".bashrc"), "w") as fh:
    fh.write("helper 2>/dev/null\nalias ll='ls -l'\n")
here, there = os.path.join(proj, "env", "bin"), os.path.join(other, "env", "bin")
plant(here)
plant(there)

r = walls(["run", *flags, "--", "true"], cwd=other)
report("a box starts in the other folder (it is in the record from now on)", r.returncode == 0, r.stderr)

for title, front in (("planted in the walled folder's environment", [here]),
                     ("planted in another walled folder's environment", [there])):
    ran()
    r = walls(["run", *flags, "--aliases", "--", "bash", "-c", "alias ll >/dev/null 2>&1; echo started"],
              front=front, HOME=home)
    did = ran()
    report(f"{title}: the box starts with the host's aliases and nothing planted is run",
           "started" in r.stdout and not did, f"ran: {did}\n{r.stdout}{r.stderr}")
    if "--no-private-pid" in flags:
        # without the flag walls asks `unshare` whether a private namespace works here
        walls(["run", "--", "true"], front=front, HOME=home)
        did = ran()
        report(f"{title}: the test for a private process namespace runs no planted unshare or true",
               not did, f"ran: {did}")
    r = walls(["config", "edit"], front=front, HOME=home, EDITOR="myed")
    did = ran()
    report(f"{title}: 'walls config edit' with EDITOR naming a planted program refuses and does not run it",
           r.returncode != 0 and "EDITOR is" in r.stderr and not did, f"ran: {did}\n{r.stderr}")
    r = walls(["config", "edit"], front=front, HOME=home, EDITOR="/usr/bin/true")
    did = ran()
    report(f"{title}: 'walls config edit' with an editor outside starts it",
           r.returncode == 0 and not did, f"ran: {did}\n{r.stderr}")

look = f"ls {secret} /mnt/secret 2>&1; echo started; echo PRELOAD=${{LD_PRELOAD:-unset}} X=${{X:-unset}}"
bind = f"{secret}:/mnt/secret,{secret}"
r = walls(["run", *flags, "--", "bash", "-c", look], APPTAINER_BIND=bind, APPTAINER_BINDPATH=bind,
          SINGULARITY_BIND=bind, SINGULARITY_BINDPATH=bind, APPTAINERENV_LD_PRELOAD="/nonexistent.so",
          APPTAINERENV_X="1")
report("APPTAINER_BIND, APPTAINER_BINDPATH, SINGULARITY_BIND and APPTAINERENV_* have no effect on a box",
       "started" in r.stdout and "key" not in r.stdout and "PRELOAD=unset X=unset" in r.stdout,
       r.stdout + r.stderr)

r = walls(["doctor"], APPTAINER_BIND=bind, front=[here])
report("walls doctor names APPTAINER_BIND and the PATH entry that is not used",
       "APPTAINER_BIND" in r.stdout + r.stderr and "is not used for host programs" in r.stdout + r.stderr,
       r.stdout + r.stderr)

r = walls(["run", *flags, "--", "bash", "-c", "echo TERM=$TERM; command -v ls >/dev/null && echo started"], TERM="xterm-256color")
report("an ordinary box still starts, with TERM passed in",
       "started" in r.stdout and "TERM=xterm-256color" in r.stdout, r.stdout + r.stderr)

print("all hold" if all(results) else "NOT all hold")
sys.exit(0 if all(results) else 1)
