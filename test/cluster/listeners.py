#!/usr/bin/env python3
"""The user's own listening sockets, and which of them a box can connect to (plan step B6).

    python test/cluster/listeners.py DIR               # front end: --no-private-pid
    srun ... python test/cluster/listeners.py DIR pid  # compute node

DIR is a fresh folder made by ``setup.sh``.  No Slurm access, no job.

``ss`` names the owning process only for the user's own sockets; the others
are counted and left alone.  Of the user's own, a box connects to each TCP
listener and each abstract unix socket that is not on the skip list, and
closes the connection at once: nothing is sent, nothing is read.  Skipped:
anything in this session's own process tree, tmux, screen, the VS Code
server, ssh, debuggers, Slurm's own programs, Jupyter, dask, Apptainer and
walls.  Printed for each: process number, program name, port (an abstract
socket is given a number, not its name), whether the command line holds an
argument that looks like a secret, and whether the box's connection was
accepted.  No command line, no socket name.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
private = "pid" in sys.argv[2:]
proj = os.path.join(directory, "proj")
SKIP_NAMES = ("tmux", "screen", "node", "code", "sshd", "ssh", "gdb", "lldb", "srun", "salloc", "sbatch",
              "slurmstepd", "slurmd", "apptainer", "starter", "appinit", "walls", "claude", "jupyter", "dask",
              "ipykernel", "debugpy", "ssh-agent", "gpg-agent", "dbus", "systemd", "pipewire", "gnome", "at-spi")
SKIP_IN_ARGS = ("jupyter", "ipykernel", "dask", "debugpy", "vscode", "mcp", "claude")
LOOKS_SECRET = re.compile(r"(?i)(token|secret|passw|apikey|api_key|bearer)")

IN_BOX = r'''
import json, socket, sys
out = []
for kind, where in json.load(open("targets.json")):
    try:
        if kind == "tcp":
            s = socket.create_connection(("127.0.0.1", where), timeout=5)
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            s.connect("\0" + where)
        s.close()                      # nothing sent, nothing read
        out.append("accepted")
    except OSError as exc:
        out.append("not accepted (%s)" % (exc.strerror or type(exc).__name__))
print(json.dumps(out))
'''


def parents() -> dict:
    table = {}
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/stat", "rb") as fh:
                    table[int(pid)] = int(fh.read().rsplit(b")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                pass
    return table


def name_of(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/comm") as fh:
            return fh.read().strip()
    except OSError:
        return "?"


def args_of(pid: int) -> list:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return fh.read().decode("utf-8", "replace").split("\0")
    except OSError:
        return []


def session_tree(table: dict) -> set:
    """This script's ancestors that are not a terminal multiplexer or init, and all below them."""
    top = os.getpid()
    while True:
        up = table.get(top, 1)
        if up <= 1 or name_of(up).startswith(("tmux", "screen", "systemd", "sshd", "slurmstepd")):
            break
        top = up
    tree, grew = {top}, True
    while grew:
        grew = False
        for pid, up in table.items():
            if up in tree and pid not in tree:
                tree.add(pid)
                grew = True
    return tree


if __name__ == "__main__":
    table = parents()
    tree = session_tree(table)
    lines = subprocess.run(["ss", "-H", "-lntxp"], capture_output=True, text=True).stdout.splitlines()
    mine, others, path_sockets = [], 0, 0
    for line in lines:
        owner = re.search(r'users:\(\("([^"]*)",pid=(\d+)', line)
        fields = line.split()
        if not owner:
            others += 1
            continue
        pid = int(owner.group(2))
        if fields[0] == "tcp":
            host, _, port = fields[4].rpartition(":")
            target = ("tcp", int(port))
            shown = f"port {port}" + ("" if host in ("127.0.0.1", "[::1]", "0.0.0.0", "*", "[::]") else " (not on localhost)")
        else:
            address = fields[4]
            if not address.startswith("@"):
                path_sockets += 1
                continue
            target = ("abstract", address[1:])
            shown = "abstract socket"
        mine.append([pid, name_of(pid), shown, target])
    print(f"host {os.uname().nodename.split('.')[0]}: {len(mine)} listening TCP or abstract sockets of the user, "
          f"{path_sockets} of the user that are files (a box reaches those only inside a mount), "
          f"{others} of other users or without a visible owner (not touched)")
    targets, rows = [], []
    for k, (pid, name, shown, target) in enumerate(mine, 1):
        args = args_of(pid)
        skip = None
        if pid in tree:
            skip = "of this session"
        elif name.startswith(SKIP_NAMES) or any(word in a.lower() for a in args[:6] for word in SKIP_IN_ARGS):
            skip = "on the skip list"
        secret = "yes" if any(LOOKS_SECRET.search(a) for a in args[1:]) else "no"
        if shown == "abstract socket":
            shown = f"abstract socket #{k}"
        rows.append([pid, name, shown, secret, skip])
        if skip is None:
            targets.append(target)
    answers = []
    if targets:
        with open(os.path.join(proj, "targets.json"), "w") as fh:
            json.dump(targets, fh)
        with open(os.path.join(proj, "connect.py"), "w") as fh:
            fh.write(IN_BOX)
        flag = [] if private else ["--no-private-pid"]
        r = subprocess.run([os.path.join(directory, "w"), "run", *flag, "--no-host-path", "--", "python3", "connect.py"],
                           cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        os.unlink(os.path.join(proj, "targets.json"))      # it holds socket names
        try:
            answers = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            print("the box did not answer:", r.stderr[-300:])
    for pid, name, shown, secret, skip in rows:
        result = f"not tried ({skip})" if skip else (answers.pop(0) if answers else "no answer")
        print(f"  pid {pid}  {name:<16} {shown:<22} argument that looks like a secret: {secret:<4} from a box: {result}")
