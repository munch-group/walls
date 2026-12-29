#!/usr/bin/env python3
"""What a box is told about itself, for real.

    srun -t 30 ... python test/cluster/info.py DIR [CLAUDE_HOME [IMAGE]]    # on a compute node

DIR is a fresh folder made by ``setup.sh``.  CLAUDE_HOME is a box home with
a Claude Code installation and no login in it (only read: its ``.local`` is
copied into this test's own box home); with it, Claude Code is started
through walls and the script watches, from the host, that it opens the
instructions file.  It stops at "Not logged in": nothing is sent.  IMAGE is
a second image to try the mounts with (only read).  One test job (ledger
numbers from 990000, account ``xy-drive``).
"""

from __future__ import annotations

import ctypes
import glob
import os
import struct
import subprocess
import sys
import threading
import time

directory = os.path.realpath(sys.argv[1])
claude_home = sys.argv[2] if len(sys.argv) > 2 else ""
other_image = sys.argv[3] if len(sys.argv) > 3 else ""
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
ledger = os.path.join(home, "slurm")
results = []
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from walls import info as I  # noqa: E402  (the constants only)
from walls.walled import scratch_name  # noqa: E402


def walls(*args, timeout=900):
    r = subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       errors="replace", timeout=timeout)
    return r.returncode, r.stdout, r.stderr.strip()


def box(script, *options):
    return walls("run", "--no-host-path", *options, "--", "bash", "-c", script)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


MARK = "=====\n"
code, out, err = box(f"cat /walls/info/info.txt; printf '{MARK}'; walls-info; printf '{MARK}'; "
                     f"cat /etc/claude-code/CLAUDE.md; printf '{MARK}'; echo WALLS_BOX=$WALLS_BOX; type -p walls-info; "
                     "ls -A /etc/claude-code | tr '\\n' ' '; echo; "
                     "for t in /walls/info/x /walls/info/info.txt /walls/info/bin/walls-info /etc/claude-code/CLAUDE.md "
                     "/etc/claude-code/managed-settings.json; do ( echo x >> $t ) 2>/dev/null && echo WROTE $t; done; "
                     "mv /etc/claude-code /etc/claude-moved 2>/dev/null && echo MOVED; "
                     "rm -f /etc/claude-code/CLAUDE.md 2>/dev/null; ls /etc/claude-code/CLAUDE.md")
parts = out.split(MARK)
text = parts[0]
report("in a box: /walls/info/info.txt, walls-info prints it, WALLS_BOX is 1, walls-info is first on PATH",
       code == 0 and len(parts) == 4 and text.startswith("This is a walls box.\n") and parts[1] == text
       and "WALLS_BOX=1\n/walls/info/bin/walls-info\n" in parts[3] and f'"{proj}"  (the walled folder)' in text
       and "It is this folder on the host" not in text and "The folders above the walled folder are empty" in " ".join(text.split()),
       text[:160] + "...\n" + parts[-1] + err[-300:])
report("in a box: /etc/claude-code holds the instructions and nothing else, and none of it can be written, "
       "added to, moved or removed",
       len(parts) == 4 and parts[2] == I.INSTRUCTIONS and "\nCLAUDE.md \n" in parts[3] and "WROTE" not in out
       and "MOVED" not in out and out.rstrip().endswith("/etc/claude-code/CLAUDE.md"), parts[-1])

code, shown, err = walls("run", "--no-host-path", "--dry-run", "--", "true")
told = shown.split("/CLAUDE.md points Claude Code to it):\n", 1)[-1].split("\n# command:", 1)[0]
report("walls run --dry-run on the host shows the text the box has", told.strip() == text.strip() and code == 0,
       f"{len(told)} and {len(text)} characters")

# a second box in the same folder, with other options, while the first runs
extra = os.path.join(directory, "extra")
os.makedirs(extra, exist_ok=True)
first = subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", "sleep 25; cat /walls/info/info.txt"], cwd=proj,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
time.sleep(8)
code, second, err = box("cat /walls/info/info.txt", "--rw", extra)
first_out, _ = first.communicate(timeout=300)
report("a second box of the same folder with another folder mounted: each box reads its own text",
       f'"{extra}"' in second and extra not in first_out and first_out == text, second[:0] + err[-200:])

code, out, err = walls("config", "set", "claude.instructions", "false", "--folder", proj)
code, out, err = box("ls /etc/claude-code 2>&1; ls /walls/info; echo WALLS_BOX=$WALLS_BOX")
report("with claude.instructions off: no /etc/claude-code in the box, /walls/info as before",
       "No such file" in out and "info.txt" in out and "WALLS_BOX=1" in out, out + err[-200:])
walls("config", "set", "claude.instructions", "true", "--folder", proj)

if other_image:
    code, out, err = box("cat /etc/claude-code/CLAUDE.md; head -1 /walls/info/info.txt; grep image: /walls/info/info.txt",
                         "--image", other_image)
    report(f"the same two mounts in another image ({os.path.basename(other_image)})",
           code == 0 and out.startswith(I.INSTRUCTIONS) and "This is a walls box." in out, out[-200:] + err[-300:])

if claude_home:
    box_home = os.path.join(home, "homes", scratch_name(proj))
    os.makedirs(box_home, exist_ok=True)
    subprocess.run(["cp", "-a", "--reflink=auto", os.path.join(claude_home, ".local"), box_home], check=True)
    program = sorted(glob.glob(os.path.join(box_home, ".local/share/claude/versions/*")))[0]
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = libc.inotify_init1(0)
    watched = {}
    for folder in glob.glob(os.path.join(home, "info", "*", "claude")):
        watched[libc.inotify_add_watch(fd, folder.encode(), 0x20 | 0x1)] = folder      # IN_OPEN | IN_ACCESS
    seen = set()

    def reader():
        while True:
            buf = os.read(fd, 65536)
            i = 0
            while i < len(buf):
                wd, mask, _cookie, n = struct.unpack_from("iIII", buf, i)
                name = buf[i + 16:i + 16 + n].split(b"\0")[0].decode()
                i += 16 + n
                seen.add((name, "open" if mask & 0x20 else "read"))

    threading.Thread(target=reader, daemon=True).start()
    in_box = "~/" + os.path.relpath(program, box_home)
    code, out, err = box(f"{in_box} -p 'say hi' 2>&1 | head -3")
    time.sleep(1)
    report("Claude Code started through walls opens and reads /etc/claude-code/CLAUDE.md (it has no login and "
           "stops there)", ("CLAUDE.md", "open") in seen and ("CLAUDE.md", "read") in seen and bool(watched),
           f"{sorted(seen)}; it said: {out.strip()[:120]}")

# the relay and Slurm access: the text of the box, and of the box of its job
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[apptainer]\nnetwork = "relay"\n\n[network]\nallow = ["api.anthropic.com:443"]\n'
             '\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(ledger, exist_ok=True)
with open(os.path.join(ledger, "last-job-number"), "w") as fh:
    fh.write("990000\n")
with open(os.path.join(proj, "job.sh"), "w") as fh:
    fh.write("#!/bin/bash\ncat /walls/info/info.txt; echo =====; cat /etc/claude-code/CLAUDE.md; echo =====; "
             "echo WALLS_BOX=$WALLS_BOX; walls-info | head -1; ( echo x >> /walls/info/info.txt ) 2>&1 | head -1\n")
code, out, err = box("cat /walls/info/info.txt; echo =====; sbatch --wait -o job-out.txt job.sh; echo wait=$?; "
                     "sleep 15; cat job-out.txt")
mine, _, rest = out.partition("=====\n")
job_text = rest.split("wait=0\n", 1)[-1]
job_parts = job_text.split("=====\n")
net = mine.split("\nNETWORK\n", 1)[-1].split("\nSLURM\n")[0]
report("under the relay with Slurm access the text names the list and the Slurm commands",
       '"api.anthropic.com:443"' in net and "walls net log" in net and "walls-limits" in mine
       and "A job runs in a box of its own with the same folders, no Slurm access and no network." in " ".join(mine.split()),
       net + err[-300:])
report("the box of its job has a text of its own (a job, no network, no Slurm), the instructions, WALLS_BOX, "
       "and cannot write them",
       "wait=0" in out and len(job_parts) == 3
       and job_parts[0].startswith("This is a walls box, started for a Slurm job.\n")
       and "None. The box of a job has no network" in job_parts[0] and "cannot submit" in job_parts[0]
       and "api.anthropic.com" not in job_parts[0] and "this job's own" in job_parts[0]
       and job_parts[1] == I.INSTRUCTIONS
       and "WALLS_BOX=1\nThis is a walls box, started for a Slurm job.\n" in job_parts[2]
       and "Read-only file system" in job_parts[2], job_text[:120] + "...\n" + job_parts[-1] + err[-300:])

folders = sorted(os.listdir(os.path.join(home, "info")))
report("the folders in WALLS_HOME/info are named by their content and nothing half-made is left",
       all(len(n) == 32 and not n.startswith(".") for n in folders) and len(folders) == (6 if other_image else 5), " ".join(folders))

print("RESULT:", "holds" if all(results) else "DOES NOT HOLD", flush=True)
sys.exit(0 if all(results) else 1)
