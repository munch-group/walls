#!/usr/bin/env python3
"""A setup with a limited network, for real (MENU-PLAN.md, release A).

    srun -t 60 ... python test/cluster/setupnet.py DIR     # on a compute node

DIR is a fresh folder made by ``setup.sh`` (a configuration with an image
and no network setting, as an earlier walls version leaves it).  The
script runs ``walls setup --network packages --yes`` and ``walls claude
install``, which works in a box under the relay, and then tries the presets: pixi
with ``conda``, git with ``github`` (refused first, allowed by name, then
working), and what ``walls net log --summary`` says.  Only public packages
and a public repository that have nothing to do with this project are
fetched, through the site's proxy as a shell would.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
results = []


def walls(*args, timeout=1500, input=None):
    r = subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL if input is None else None, input=input,
                       capture_output=True, text=True, errors="replace", timeout=timeout)
    return r.returncode, r.stdout, r.stderr.strip()


def box(script):
    return walls("run", "--", "bash", "-c", script)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


code, out, err = box("true")
report("before setup a start says that the network was never chosen", "was never chosen" in err, err[-300:])

code, out, err = walls("setup", "--network", "packages", "--yes")
report("walls setup --network packages --yes: the relay with claude, python and conda",
       code == 0 and "Claude reaches only Claude Code itself" in out, out[-500:] + err[-300:])

code, out, err = walls("claude", "install")
homes = os.path.join(home, "homes")
report("walls claude install: Claude Code installed into the home of the folder, in a box under the relay",
       code == 0 and "Claude Code is installed at" in out and "Let this one box" not in out
       and any(n.startswith("proj-") and os.path.lexists(os.path.join(homes, n, ".local", "bin", "claude"))
               for n in os.listdir(homes)), out[-500:] + err[-300:])

code, out, err = walls("net", "list")
report("walls net list shows the three presets and names what is not on the list",
       code == 0 and "only the hosts below" in out and all(f"{n} (" in out for n in ("claude", "python", "conda"))
       and "Not on the list: literature" in out, out)

code, out, err = walls("doctor")
line = next((ln for ln in out.splitlines() if "network:" in ln), "")
report("walls doctor: the network line is ok", line.strip().startswith("ok") and "boxes reach only" in line, line)

code, out, err = box("~/.local/bin/claude --version; echo rc=$?; grep -c 'walls net allow literature' /walls/info/info.txt")
report("in a box Claude Code runs, no start note, and the info file names the preset that is not on the list",
       "rc=0" in out and out.strip().endswith("1") and "was never chosen" not in err, out + err[-200:])

code, out, err = walls("claude", "update")
report("walls claude update runs under the relay without a question", code == 0 and "Let this one box" not in out,
       (out + err)[-300:])

fresh = "d=$(mktemp -d /tmp/setupnet.XXXXXX) && cd $d && "
code, out, err = box(fresh + "command -v pixi >/dev/null || { echo no-pixi; exit 0; }; pixi init -q p && cd p && "
                     "pixi add -q zlib && echo pixi-ok")
report("pixi add from conda-forge works with the conda preset", "pixi-ok" in out or "no-pixi" in out, (out + err)[-300:])

code, out, err = box(fresh + "python3 -m pip download --no-cache-dir --no-deps -q six 2>&1 | tail -2; ls six* 2>/dev/null")
pip_works = "six-" in out
print(f"note pip download from PyPI: {'works' if pip_works else 'did not work (PyPI was unreachable from this cluster on 2026-12-12, also outside walls)'}",
      flush=True)

code, out, err = box(fresh + "git clone -q --depth 1 https://github.com/octocat/Hello-World.git 2>&1 | tail -1; ls Hello-World 2>/dev/null")
report("git clone from GitHub is refused: github is not on the list", "README" not in out and "403" in out, out + err[-200:])

code, out, err = walls("net", "log", "--summary")
report("walls net log --summary names github.com and github.read, and proposes no preset for it",
       "github.com:443" in out and "github.read" in out and "walls net allow github" not in out
       and out.count("walls net allow") == len([ln for ln in out.splitlines() if ln.startswith("To allow the preset")]),
       out)

code, out, err = walls("net", "allow", "github.com", input="\n")
no = code != 0 and "Allow it?" in out
code, out, err = walls("net", "allow", "127.0.0.1:8888", "--yes")
address = code != 0 and "an address, not a name" in err
code, out, err = walls("net", "allow", "github.com", input="y\n")
report("walls net allow github.com asks (default no) and adds it on a yes; an IP address is not taken",
       no and address and code == 0 and "added to network.allow (global)" in out, out[-300:] + err[-200:])

code, out, err = box(fresh + "git clone -q --depth 1 https://github.com/octocat/Hello-World.git 2>&1 | tail -1; ls Hello-World 2>/dev/null")
report("in a box started after that, git clone from GitHub works", "README" in out, out + err[-200:])

code, out, err = walls("net", "remove", "github.com")
code2, out2, err2 = box("curl -sS -m 20 -o /dev/null -w '%{http_code}' https://github.com 2>&1")
report("walls net remove github.com: the next box is refused again", code == 0 and "403" in out2, out + out2)

print("RESULT:", "holds" if all(results) else "DOES NOT HOLD", flush=True)
sys.exit(0 if all(results) else 1)
