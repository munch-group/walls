#!/usr/bin/env python3
"""Which hosts a tool needs under the relay (MENU-PLAN.md, presets).

    srun -t 60 ... python test/cluster/presets.py DIR [NAME ...]     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  For each tool the script
starts with an empty ``network.allow`` (plus what an earlier tool of the
same group needed), runs the tool in a box under the relay, reads what
was refused from the relay's log, adds it, and runs again, until the tool
works or nothing new is refused.  It prints the list each tool ended
with.  Only public packages and repositories that have nothing to do with
this project are fetched, through the site's proxy as a shell would.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
only = sys.argv[2:]
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
log = os.path.join(home, "net", "relay.log")
config = os.path.join(home, "config.toml")
base = open(config).read()

FRESH = "d=$(mktemp -d /tmp/preset.XXXXXX) && cd $d && "
TOOLS = [
    # (group, name, command run by bash in the box; exit 0 means the tool worked)
    ("python", "pip download", FRESH + "python3 -m pip download --no-cache-dir --no-deps -q six"),
    ("python", "pip install in a venv", FRESH + "python3 -m venv v && v/bin/pip install --no-cache-dir -q requests"),
    ("python", "uv", FRESH + "command -v uv >/dev/null || exit 99; uv venv -q v && VIRTUAL_ENV=$d/v uv pip install -q --no-cache tomli"),
    ("conda", "pixi add (conda-forge)", FRESH + "command -v pixi >/dev/null || exit 99; pixi init -q p && cd p && pixi add -q zlib"),
    ("conda", "pixi add (bioconda)", FRESH + "command -v pixi >/dev/null || exit 99; pixi init -q -c conda-forge -c bioconda p && cd p && pixi add -q seqtk"),
    ("conda", "pixi add --pypi", FRESH + "command -v pixi >/dev/null || exit 99; pixi init -q p && cd p && pixi add -q python=3.12 && pixi add -q --pypi six"),
    ("conda", "conda or mamba create", FRESH + "c=$(command -v mamba || command -v conda || command -v micromamba) || exit 99; "
                                        "$c create -y -q -p $d/e -c conda-forge zlib"),
    ("github", "git clone over https", FRESH + "git clone -q --depth 1 https://github.com/octocat/Hello-World.git"),
    ("github", "git ls-remote", "git ls-remote -q https://github.com/octocat/Hello-World.git HEAD >/dev/null"),
    ("github", "a raw file", "curl -fsSL -m 60 -o /dev/null https://raw.githubusercontent.com/octocat/Hello-World/master/README"),
    ("github", "a release download", "curl -fsSL -m 120 -o /dev/null https://github.com/cli/cli/releases/download/v2.40.0/gh_2.40.0_checksums.txt"),
    ("github", "a source archive", "curl -fsSL -m 120 -o /dev/null https://github.com/octocat/Hello-World/archive/refs/heads/master.tar.gz"),
    ("github", "the API", "curl -fsSL -m 60 -o /dev/null https://api.github.com/repos/octocat/Hello-World"),
    ("r", "R install.packages (CRAN)", FRESH + "command -v Rscript >/dev/null || exit 99; mkdir l && "
                                       "Rscript -e 'install.packages(\"jsonlite\", lib=\"l\", repos=\"https://cloud.r-project.org\")' >/dev/null 2>&1 "
                                       "&& ls l/jsonlite >/dev/null"),
    # pipefail, and the program must be there: a refused download gives bash nothing to run, which ends well
    ("claude", "the installer", "set -o pipefail; curl -fsSL -m 300 https://claude.ai/install.sh | bash >/dev/null 2>&1 "
                                "&& test -x ~/.local/bin/claude"),
    ("claude", "claude update", "c=$(ls ~/.local/bin/claude 2>/dev/null) || exit 99; $c update >/dev/null 2>&1"),
    ("claude", "claude -p without a login", "c=$(ls ~/.local/bin/claude 2>/dev/null) || exit 99; $c -p hi 2>&1 | grep -q 'Not logged in'"),
]


def write_config(allow):
    with open(config, "w") as fh:
        fh.write(base + '\n[apptainer]\nnetwork = "relay"\n\n[network]\nallow = ' + json.dumps(sorted(allow)) + "\n")


def refused():
    """Targets in the relay's log, in order, without repeats."""
    found = []
    try:
        lines = open(log).read().splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        target = entry.get("target")
        if target and entry.get("status") == 403 and target not in found:
            found.append(target)
    return found


def run(command):
    r = subprocess.run([w, "run", "--", "bash", "-c", command], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, errors="replace", timeout=1500)
    return r.returncode, (r.stdout + r.stderr).strip()


groups = {}
for group, name, command in TOOLS:
    if only and group not in only:
        continue
    allow = set(groups.get(group, []))
    needed = []
    code, out = 1, ""
    for attempt in range(12):
        if os.path.exists(log):
            os.remove(log)
        write_config(allow)
        code, out = run(command)
        new = [t for t in refused() if t not in allow]
        if code == 0 or not new:
            break
        needed += new
        allow.update(new)
    state = "works" if code == 0 else "not in this box" if code == 99 else f"FAILS (exit {code})"
    left = [t for t in refused() if t not in allow]
    print(f"{group:8} {name:28} {state}; needed: {' '.join(needed) or '-'}"
          + (f"; still refused: {' '.join(left)}" if left else ""), flush=True)
    if code not in (0, 99):
        print("         " + out[-300:].replace("\n", "\n         "), flush=True)
    if code == 0:
        groups.setdefault(group, [])
        groups[group] += [t for t in needed if t not in groups[group]]

print()
for group, entries in groups.items():
    print(f"{group}: {' '.join(sorted(entries)) or '(nothing)'}")
write_config([])
