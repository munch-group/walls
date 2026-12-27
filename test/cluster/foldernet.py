#!/usr/bin/env python3
"""The network of one folder: its own hosts beside those for all folders, and its own kind of network.

    srun ... python test/cluster/foldernet.py DIR      # on a compute node

DIR is a fresh folder made by ``setup.sh``.  For all folders the network is
limited to a list with one host.  Three walled folders:

- ``proj`` has one more host of its own (``walls net allow`` in it);
- ``other`` has nothing of its own, and later ``apptainer.network = none``;
- ``third`` has ``apptainer.network = host`` of its own.

A box in each asks three hosts by https and prints, per host, what the
proxy it was given answered to the CONNECT: 200 (let through), 403 (the
relay refused it) or 000 (no proxy answered: no network).  Then a box in
``proj`` and one in ``third`` each submit one job that asks the same.
Nothing is sent to the hosts but the request for ``/``.  Two test jobs,
ledger numbers from 992000, account ``xy-drive``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
w = os.path.join(directory, "w")
home = os.path.join(directory, "wallshome")
log = os.path.join(home, "net", "relay.log")
ALL, OWN, NEVER = "api.anthropic.com", "claude.ai", "downloads.claude.ai"
results = []
folders = {}
for name in ("proj", "other", "third"):
    folders[name] = os.path.join(directory, name)
    os.makedirs(folders[name], exist_ok=True)


def walls(where: str, *args: str):
    return subprocess.run([w, *args], cwd=folders[where], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=900)


def report(title: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail and not ok:
        print("       " + detail.strip().replace("\n", "\n       ")[-700:], flush=True)


def refused(where: str) -> list:
    """The hosts the relay refused boxes of the folder *where*, sorted."""
    found = set()
    try:
        lines = open(log).read().splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("folder") == folders[where] and entry.get("status") == 403:
            found.add(str(entry.get("target")))
    return sorted(found)


if not (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")):
    print("no proxy on this host: run this on a compute node")
    sys.exit(2)
ASK = " ".join(f"$(curl -sS -o /dev/null -w '%{{http_connect}}' --max-time 20 https://{h}/ 2>/dev/null)"
               for h in (ALL, OWN, NEVER))
box = ["--no-host-path", "--", "bash", "-c", f'echo "box {ASK}"']

r = walls("proj", "config", "set", "apptainer.network", "relay", "--global")
r2 = walls("proj", "net", "allow", ALL, "--global", "--yes")
r3 = walls("proj", "net", "allow", OWN, "--yes")
report("the settings are taken: a list for all folders, and one more host for the folder proj",
       r.returncode == 0 and r2.returncode == 0 and r3.returncode == 0 and "(global)" in r2.stdout
       and f"for {folders['proj']}" in r3.stdout, r.stderr + r2.stdout + r2.stderr + r3.stdout + r3.stderr)
r = walls("proj", "net", "list")
report("walls net list in proj shows both hosts, in other only the one for all folders",
       OWN in r.stdout and ALL in r.stdout and OWN not in walls("other", "net", "list").stdout, r.stdout)

r = walls("proj", "run", *box)
report("a box in proj reaches the host for all folders and the folder's own, and no other",
       "box 200 200 403" in r.stdout and refused("proj") == [f"{NEVER}:443"], r.stdout + r.stderr[-400:])
r = walls("other", "run", *box)
report("a box in other reaches the host for all folders only: proj's host is refused there",
       "box 200 403 403" in r.stdout and refused("other") == sorted([f"{OWN}:443", f"{NEVER}:443"]),
       r.stdout + r.stderr[-400:])

r0 = walls("other", "config", "set", "apptainer.network", "none")
r = walls("other", "run", *box)
report("other with a network kind of its own (none): its box has no network",
       r0.returncode == 0 and "box 000 000 000" in r.stdout, r0.stderr + r.stdout + r.stderr[-400:])
r = walls("proj", "run", *box)
report("proj is as before: the kind of network of another folder does not reach it",
       "box 200 200 403" in r.stdout, r.stdout + r.stderr[-400:])
r0 = walls("third", "config", "set", "apptainer.network", "host")
r = walls("third", "run", *box)
report("third with a network kind of its own (host): its box has the machine's network, no relay",
       r0.returncode == 0 and "box 200 200 200" in r.stdout and refused("third") == [],
       r0.stderr + r.stdout + r.stderr[-400:])

# jobs: the box of a job has no network when its box had a list, and the network when its box had it
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\n'
             "user_max_jobs = 200\n")     # jobs of the owner's own boxes count against the limit for all boxes
os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
    fh.write("992000\n")
inside = ("id=$(sbatch --parsable -o out-%j.txt job.sh) || exit 1; echo submitted $id; "
          "for i in $(seq 60); do [ -z \"$(squeue -h -j $id 2>/dev/null)\" ] && break; sleep 5; done; "
          "sleep 20; cat out-$id.txt")
for where, want, what in (("proj", "job 000 000 000", "a job from a box in proj (a list of hosts) has no network"),
                          ("third", "job 200 200 200", "a job from a box in third (the machine's network) has it")):
    with open(os.path.join(folders[where], "job.sh"), "w") as fh:
        fh.write(f'#!/bin/bash\necho "job {ASK}"\n')
    r = walls(where, "run", "--no-host-path", "--", "bash", "-c", inside)
    report(what, "submitted" in r.stdout and want in r.stdout, r.stdout + r.stderr[-400:])

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
