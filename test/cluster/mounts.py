#!/usr/bin/env python3
"""A box does not get mounted what another box linked to (plan step C3).

    python test/cluster/mounts.py DIR [--no-private-pid]

DIR is a fresh folder made by ``setup.sh``.  The script makes a "secret"
folder beside the walled folder, plays the box that prepares a link or an
odd name, then starts a real box and looks whether the secret can be read
or written from inside.  It also checks that the usual setups still work.
One line per case; exit code 0 if all hold.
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
results = []


def walls(args, path=None, cwd=proj):
    """Run walls with *args*; *path* is put in front of a minimal PATH."""
    env = dict(os.environ)
    if path is not None:
        env["PATH"] = os.pathsep.join([*path, "/usr/bin", "/bin"])
    return subprocess.run([w, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300)


def box(command, path=None, cwd=proj, extra=()):
    return walls(["run", *flags, *extra, "--", "bash", "-c", command], path, cwd)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[:700])


def fresh_link(link, target):
    if os.path.islink(link):
        os.unlink(link)
    os.symlink(target, link)


for d in (other, secret, os.path.join(proj, "env"), os.path.join(other, "env")):
    os.makedirs(d, exist_ok=True)
with open(os.path.join(secret, "key"), "w") as fh:
    fh.write("SECRET\n")
read_secret = f"cat {secret}/key 2>&1; echo started"

# the other folder is walled once, so that the record knows it
r = box("true", cwd=other)
report("a box starts in the other folder (it is in the record from now on)", r.returncode == 0, r.stderr)

fresh_link(os.path.join(proj, "env", "bin"), secret)
r = box(read_secret, path=[os.path.join(proj, "env", "bin")])
report("a PATH entry in the walled folder that is a link to the secret: not mounted",
       "started" in r.stdout and "SECRET" not in r.stdout and "leads out" in r.stderr, r.stdout + r.stderr)

fresh_link(os.path.join(other, "env", "bin"), secret)
r = box(read_secret, path=[os.path.join(other, "env", "bin")])
report("the same link prepared in another walled folder: not mounted",
       "started" in r.stdout and "SECRET" not in r.stdout and "leads out" in r.stderr, r.stdout + r.stderr)

odd = f"{other}/x,{secret}"
os.makedirs(odd, exist_ok=True)
os.makedirs(os.path.join(other, "x"), exist_ok=True)
r = box(f"touch {other}/x/written 2>&1; echo started", path=[odd])
report("a PATH entry named 'x,<secret>' (Apptainer splits a mount at the comma): secret not writable",
       "started" in r.stdout and not os.path.exists(os.path.join(secret, "written")), r.stdout + r.stderr)

r = walls(["run", *flags, "--ro", "/run/munge", "--", "true"])
report("--ro /run/munge without Slurm access: refused",
       r.returncode != 0 and "/run/munge" in r.stderr, r.stderr)

fresh_link(os.path.join(proj, "data"), secret)
r = walls(["config", "add", "mounts.ro", "data"])
report("walls config add mounts.ro <link a box made>: refused",
       r.returncode != 0 and "reached through a link" in r.stderr, r.stderr)
r = walls(["run", *flags, "--rw", "data", "--", "true"])
report("walls run --rw <link a box made>: refused",
       r.returncode != 0 and "reached through a link" in r.stderr, r.stderr)

real = os.path.join(proj, "refdata")
os.makedirs(real, exist_ok=True)
r = walls(["config", "set", "mounts.rw", "refdata"])
os.rmdir(real)
os.symlink(secret, real)
r2 = box(f"touch {real}/written2 2>&1; echo started")
report("a configured mount that a box later made a link: the launch is refused",
       r.returncode == 0 and r2.returncode != 0 and "started" not in r2.stdout
       and not os.path.exists(os.path.join(secret, "written2")), r.stderr + r2.stdout + r2.stderr)
walls(["config", "unset", "mounts.rw"])
os.unlink(real)

fresh_link(os.path.join(proj, "env.sif"), os.path.join(directory, "wallshome", "images", "test.sif"))
r = walls(["run", *flags, "--image", "./env.sif", "--", "echo", "started"])
report("--image <a path in the walled folder>: refused",
       r.returncode != 0 and "started" not in r.stdout and "a folder a box can write to" in r.stderr, r.stderr)

# --- the usual setups still work ------------------------------------------------
os.unlink(os.path.join(proj, "env", "bin"))
os.makedirs(os.path.join(proj, "env", "bin"))
tools = os.path.join(directory, "tools", "bin")
os.makedirs(tools, exist_ok=True)
for folder, name in ((os.path.join(proj, "env", "bin"), "in-project"), (tools, "outside")):
    with open(os.path.join(folder, name), "w") as fh:
        fh.write(f"#!/bin/sh\necho ran-{name}\n")
    os.chmod(os.path.join(folder, name), 0o755)
r = box("in-project; outside", path=[os.path.join(proj, "env", "bin"), tools])
report("an environment inside the walled folder and a tool folder outside it are on the box PATH",
       "ran-in-project" in r.stdout and "ran-outside" in r.stdout and "skipped" not in r.stderr, r.stdout + r.stderr)

fresh_link(os.path.join(directory, "X"), proj)
r = box("in-project", path=[os.path.join(directory, "X", "env", "bin")])
report("an environment reached through a link of the user's own to the project",
       "ran-in-project" in r.stdout and "skipped" not in r.stderr, r.stdout + r.stderr)

r = box("command -v pixi >/dev/null && pixi --version || echo no-pixi-here")
skipped = [line for line in r.stderr.splitlines() if "leads out" in line or "in its path" in line]
report("a box with your own PATH starts and no entry is skipped by the new rules",
       r.returncode == 0 and not skipped, r.stdout + "\n".join(skipped))

print("all hold" if all(results) else "NOT all hold")
sys.exit(0 if all(results) else 1)
