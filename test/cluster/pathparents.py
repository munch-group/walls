#!/usr/bin/env python3
"""A box gets the folder a PATH entry lies in only when it is named (plan step C23).

    python test/cluster/pathparents.py DIR [--no-private-pid]

DIR is a fresh folder made by ``setup.sh``.  The script makes a stand-in for
a tool installed under the home (``DIR/tool/bin`` with a program, and a
``DIR/tool/secret`` beside it, as ``~/.cargo/credentials.toml`` lies beside
``~/.cargo/bin``), puts ``tool/bin`` on the ``PATH`` and starts real boxes.
Nothing is made in the real home.  One line per case; exit code 0 if all hold.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
flags = sys.argv[2:]
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
tool = os.path.join(directory, "tool")
results = []


def walls(args, path=(), cwd=proj):
    """Run walls with *args*; *path* is put in front of a minimal PATH."""
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([*path, "/usr/bin", "/bin"])
    return subprocess.run([w, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=600)


def box(command, path=()):
    return walls(["run", *flags, "--", "bash", "-c", command], path)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[:700])


os.makedirs(os.path.join(tool, "bin"), exist_ok=True)
with open(os.path.join(tool, "bin", "hello-tool"), "w") as fh:
    fh.write("#!/bin/sh\necho tool-ran\n")
os.chmod(os.path.join(tool, "bin", "hello-tool"), 0o755)
with open(os.path.join(tool, "secret"), "w") as fh:
    fh.write("SECRET\n")
look = f"hello-tool; cat {tool}/secret 2>&1; echo started"
on_path = [os.path.join(tool, "bin")]

r = box(look, on_path)
report("not named: the program runs, the file beside bin is not in the box",
       "tool-ran" in r.stdout and "SECRET" not in r.stdout and "started" in r.stdout, r.stdout + r.stderr[-300:])
report("not named: the launch says which folder came without its parent",
       "without the folder they lie in" in r.stderr and on_path[0] in r.stderr)
r = box("echo started", on_path)
report("the note is printed once per folder, not at the next start",
       "without the folder they lie in" not in r.stderr and "started" in r.stdout, r.stderr[-300:])
r = walls(["check"], on_path)
report("walls check lists it with the line that adds it",
       f"walls config add path.parents {tool}" in r.stdout, r.stdout[-600:])

other = os.path.join(directory, "other")
os.makedirs(other, exist_ok=True)
r = walls(["config", "add", "path.parents", tool], on_path)
r1 = box(look, on_path)
r2 = walls(["run", *flags, "--", "bash", "-c", look], on_path, cwd=other)
report("path.parents set for one folder counts there and not in another folder",
       r.returncode == 0 and "SECRET" in r1.stdout and "started" in r2.stdout and "SECRET" not in r2.stdout,
       r.stderr + r1.stdout + r2.stdout + r2.stderr[-300:])
walls(["config", "unset", "path.parents"], on_path)
r = box(look, on_path)
report("... and no more after it is unset", "started" in r.stdout and "SECRET" not in r.stdout, r.stdout)
r = walls(["config", "add", "path.parents", tool, "--global"], on_path)
report("path.parents is set for all folders", r.returncode == 0, r.stdout + r.stderr)
r = box(look, on_path)
report("named: the folder beside bin is in the box",
       "tool-ran" in r.stdout and "SECRET" in r.stdout, r.stdout + r.stderr[-300:])
r = box(f"touch {tool}/secret2 2>&1; echo started", on_path)
report("named: still read-only", not os.path.exists(os.path.join(tool, "secret2")) and "started" in r.stdout,
       r.stdout)

# the usual setup: pixi global tools (the default named parent) and a pixi project in the walled folder
pixi_bin = os.path.expanduser("~/.pixi/bin")
if os.path.exists(os.path.join(pixi_bin, "pixi")):
    r = box("pixi --version; echo started", [pixi_bin])
    report("a pixi global tool runs in the box (~/.pixi is named by default)",
           "pixi " in r.stdout and "started" in r.stdout, r.stdout + r.stderr[-300:])
    r = box("[ -e pixi.toml ] || pixi init -q . >/dev/null 2>&1; pixi run echo pixi-run-ok 2>&1 | tail -2",
            [pixi_bin])
    report("pixi run works in the walled folder", "pixi-run-ok" in r.stdout, r.stdout[-400:] + r.stderr[-300:])
else:
    print("skip pixi: no ~/.pixi/bin/pixi on this host")

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
