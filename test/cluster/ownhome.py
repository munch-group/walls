#!/usr/bin/env python3
"""A box home of its own for each folder: nothing a box writes there reaches the boxes of another folder.

    srun ... python test/cluster/ownhome.py DIR [install]     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  Three walled folders: ``proj``
and ``other`` with a home of their own each (the default), and ``third``
with the shared home (``paths.own_home = false``).

- A box in ``proj`` writes a file, a line in ``.bashrc`` and a program in
  ``~/.local/bin`` into its home.  A later box in ``proj`` has all three;
  a box in ``other`` and one in ``third`` have none of them.
- The same from ``third`` (the shared home): not there in ``proj``.
- A job submitted from a box in ``proj`` has the home of ``proj``.
- What a box is told says whose home it is.

With ``install``: Claude Code is installed into the home of ``proj`` with
the network limited to the preset ``claude`` for that folder, and is then
there in ``proj`` and not in ``other`` (a download of a few hundred MB).
One test job, ledger numbers from 993000, account ``xy-drive``.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
install = sys.argv[2:3] == ["install"]
w = os.path.join(directory, "w")
home = os.path.join(directory, "wallshome")
results = []
folders = {}
for name in ("proj", "other", "third"):
    folders[name] = os.path.join(directory, name)
    os.makedirs(folders[name], exist_ok=True)


def walls(where: str, *args: str, timeout: int = 900):
    return subprocess.run([w, *args], cwd=folders[where], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)


def box(where: str, command: str):
    return walls(where, "run", "--no-host-path", "--", "bash", "-c", command)


def report(title: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail and not ok:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


LOOK = ('echo "file:$(cat ~/left-here 2>/dev/null)" "rc:$(grep -c MARK ~/.bashrc 2>/dev/null)" '
        '"prog:$(~/.local/bin/planted 2>/dev/null)" "home:$HOME"')
LEAVE = ('echo from-{0} > ~/left-here; echo "# MARK {0}" >> ~/.bashrc; mkdir -p ~/.local/bin; '
         'printf "#!/bin/sh\\necho planted-by-{0}\\n" > ~/.local/bin/planted; chmod +x ~/.local/bin/planted; echo left')

r = walls("third", "config", "set", "paths.own_home", "false")
report("the setting is taken for one folder", r.returncode == 0, r.stdout + r.stderr)
homes = os.path.join(home, "homes")
before = sorted(os.listdir(homes)) if os.path.isdir(homes) else []
r = box("proj", LEAVE.format("proj"))
made = sorted(os.listdir(homes)) if os.path.isdir(homes) else []
report("the first box in proj makes the home of proj, under the walls home, and writes into it",
       "left" in r.stdout and not before and len(made) == 1 and made[0].startswith("proj-")
       and os.path.isfile(os.path.join(homes, made[0], "left-here")), r.stdout + r.stderr[-500:] + str(made))
r = box("proj", LOOK)
report("a later box in proj has the file, the line in .bashrc and the program",
       "file:from-proj" in r.stdout and "rc:1" in r.stdout and "prog:planted-by-proj" in r.stdout, r.stdout + r.stderr[-300:])
r = box("other", LOOK)
report("a box in other (a home of its own) has none of them",
       "file: " in r.stdout and "rc:0" in r.stdout and "prog: " in r.stdout, r.stdout + r.stderr[-300:])
r = box("third", LOOK)
report("a box in third (the shared home) has none of them",
       "file: " in r.stdout and "rc:0" in r.stdout and "prog: " in r.stdout, r.stdout + r.stderr[-300:])
r = box("third", LEAVE.format("third"))
r2 = box("proj", LOOK)
report("what a box in third leaves in the shared home does not reach proj",
       "left" in r.stdout and "file:from-proj" in r2.stdout and "prog:planted-by-proj" in r2.stdout
       and os.path.isfile(os.path.join(home, "home", "left-here")), r.stdout + r2.stdout + r2.stderr[-300:])
r, r2 = walls("proj", "run", "--dry-run"), walls("third", "run", "--dry-run")
report("a box is told whose home it has",
       "belongs to the boxes of" in r.stdout and "All of the user's boxes share" in r2.stdout, r.stdout[-600:])
r = walls("proj", "config", "walled")
report("the record of what boxes can write holds both homes",
       os.path.join(homes, made[0] if made else "?") in r.stdout and os.path.join(home, "home") in r.stdout, r.stdout)

with open(os.path.join(home, "config.toml")) as fh:
    text = fh.read()
with open(os.path.join(home, "config.toml"), "w") as fh:       # beside what the commands above wrote
    fh.write('[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n\n' + text)
os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
    fh.write("993000\n")
with open(os.path.join(folders["proj"], "job.sh"), "w") as fh:
    fh.write(f"#!/bin/bash\n{LOOK}\n")
r = walls("proj", "run", "--no-host-path", "--", "bash", "-c",
          "id=$(sbatch --parsable -o out-%j.txt job.sh) || exit 1; echo submitted $id; "
          "for i in $(seq 60); do [ -z \"$(squeue -h -j $id 2>/dev/null)\" ] && break; sleep 5; done; "
          "sleep 20; cat out-$id.txt")
report("a job from a box in proj has the home of proj",
       "submitted" in r.stdout and "file:from-proj" in r.stdout and "prog:planted-by-proj" in r.stdout,
       r.stdout + r.stderr[-400:])

if install:
    r1 = walls("proj", "config", "set", "apptainer.network", "relay")
    r2 = walls("proj", "net", "allow", "claude", "--yes")
    r = walls("proj", "claude", "install", timeout=1800)
    there = os.path.lexists(os.path.join(homes, made[0], ".local", "bin", "claude")) if made else False
    report("Claude Code is installed into the home of proj, with only the preset claude for that folder",
           r1.returncode == 0 and r2.returncode == 0 and r.returncode == 0 and there, r.stdout[-700:] + r.stderr[-500:])
    r, r2 = box("proj", "claude --version"), box("other", "claude --version 2>&1; echo rc=$?")
    report("it runs in a box in proj and is not there in a box in other",
           r.returncode == 0 and "Claude Code" in r.stdout and "rc=127" in r2.stdout, r.stdout + r.stderr[-300:] + r2.stdout)
    r = walls("other", "doctor")
    report("walls doctor in other says Claude Code is missing there", "missing: run 'walls claude install'" in r.stdout,
           r.stdout)

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
