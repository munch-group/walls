#!/usr/bin/env python3
"""A box with the network relay, for real.

    srun -t 30 ... python test/cluster/relay.py DIR     # on a compute node

DIR is a fresh folder made by ``setup.sh``.  The script sets
``apptainer.network = relay`` with ``api.anthropic.com:443`` as the only
entry of ``network.allow``, and starts a listener of its own on the host's
``127.0.0.1`` to see that a box cannot reach it.  From the box, ``curl``
makes one https request to the allowed host (through the site's proxy when
the host has one) and tries others that must be refused before anything
leaves the host.  One test job (ledger numbers from 980000, account
``xy-drive``).  Nothing else is sent anywhere.
"""

from __future__ import annotations

import os
import pty
import select
import signal
import socket
import subprocess
import sys
import threading
import time

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
ledger = os.path.join(home, "slurm")
results = []


def walls(*args, timeout=900):
    r = subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       errors="replace", timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def box(script, *options):
    return walls("run", "--no-host-path", *options, "--", "bash", "-c", script)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-800:], flush=True)


def relays_of(pid):
    """Process numbers of the relay processes whose parent is *pid*."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                parent = int(fh.read().rsplit(")", 1)[1].split()[1])
            with open(f"/proc/{name}/cmdline", "rb") as fh:
                line = fh.read()
        except (OSError, ValueError, IndexError):
            continue
        if parent == pid and b"walls.relay" in line:
            found.append(int(name))
    return found


def alive(pid):
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


# a listener of the script's own on the host: what a box must not reach
listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.listen(8)
port = listener.getsockname()[1]
reached = []


def accept():
    while True:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        reached.append(1)
        conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 9\r\n\r\nreached!\n")
        conn.close()


threading.Thread(target=accept, daemon=True).start()
print(f"host {os.uname().nodename.split('.')[0]}; the host has a proxy: "
      f"{'yes' if os.environ.get('https_proxy') or os.environ.get('HTTPS_PROXY') else 'no'}", flush=True)

for args in (["config", "set", "apptainer.network", "relay", "--global"],
             ["config", "add", "network.allow", "api.anthropic.com:443", "--global"]):
    code, out, err = walls(*args)
    if code != 0:
        sys.exit(f"could not set up: {args} {err}")
code, out, err = walls("check")
lines = [line.strip() for line in out.splitlines() if "network:" in line]
report("walls check names what boxes reach", any("api.anthropic.com:443" in line for line in lines), "\n".join(lines))

CURL = "curl -sS -m 40 -o /dev/null -w 'http=%{http_code}'"
code, out, err = box(f"env | grep -i proxy | sort | tr '\\n' ' '; echo; ls /walls/net/run /walls/net/bin | tr '\\n' ' '; echo; "
                     f"{CURL} https://api.anthropic.com/v1/models; echo \" rc=$?\"")
answered = any(f"http={c}" in out for c in ("401", "404", "200", "403", "405")) and "rc=0" in out
report("from the box, https to the one allowed host gets an answer of that host (401 without a key)",
       answered and "127.0.0.1:3128" in out and "relay.sock" in out and "walls-net" in out, out + "\n" + err[-300:])

code, out, err = box(f"{CURL} https://github.com/ 2>&1; echo \" rc=$?\"; "
                     f"{CURL} https://api.anthropic.com:8443/ 2>&1; echo \" rc=$?\"; "
                     f"{CURL} http://api.anthropic.com/ 2>&1; echo \" rc=$?\"; "
                     f"{CURL} -k https://160.79.104.10/ 2>&1; echo \" rc=$?\"")
report("a host that is not on the list, another port of the allowed host, plain http and an IP address are refused",
       out.count("rc=0") <= 1 and "http=200" not in out and ("403" in out or "405" in out), out)
code, out, err = walls("net", "log")
report("'walls net log' names what was refused, once each, and not the host that was reached",
       all(t in out for t in ("403  github.com:443", "403  api.anthropic.com:8443", "403  160.79.104.10:443", "405  -"))
       and out.count("github.com:443") == 1 and "api.anthropic.com:443" not in out and proj in out, out)

code, out, err = box(f"{CURL} --noproxy '*' http://127.0.0.1:{port}/ 2>&1; echo \" rc=$?\"; "
                     f"{CURL} -p -x http://127.0.0.1:3128 http://127.0.0.1:{port}/ 2>&1; echo \" rc=$?\"; "
                     f"{CURL} --noproxy '*' https://api.anthropic.com/ 2>&1; echo \" rc=$?\"; "
                     f"exec 3<>/dev/tcp/127.0.0.1/{port} && echo direct-open || echo direct-closed")
report("the host's own listener on 127.0.0.1 is not reached: not directly, not through the relay; and nothing "
       "goes out past the relay", not reached and "rc=0" not in out and "direct-closed" in out, out + "\n" + err[-200:])

# an interactive box on a pseudo-terminal
pid, fd = pty.fork()
if pid == 0:
    os.chdir(proj)
    os.execve(w, [w, "run", "--no-host-path"], {**os.environ, "TERM": "xterm"})
shown, typed, last, deadline = b"", [b"echo proxy=$https_proxy marker-$((6*7))\n", b"exit\n"], time.time(), time.time() + 180
while time.time() < deadline:
    ready, _, _ = select.select([fd], [], [], 1)
    if ready:
        try:
            data = os.read(fd, 65536)
        except OSError:
            break
        if not data:
            break
        shown += data
        last = time.time()
    elif typed and time.time() - last > 4:
        os.write(fd, typed.pop(0))
        last = time.time()
_, status = os.waitpid(pid, 0)
text = shown.decode("utf-8", "replace")
report("an interactive box under the relay: prompt, a typed command, exit",
       os.waitstatus_to_exitcode(status) == 0 and "marker-42" in text and "proxy=http://127.0.0.1:3128" in text, text[-300:])

# the box of a job has no network at all
with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
os.makedirs(ledger, exist_ok=True)
with open(os.path.join(ledger, "last-job-number"), "w") as fh:
    fh.write("980000\n")
site = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or ""
job = (f"echo proxy-variables=$(env | grep -ci proxy); ls /walls/net 2>&1 | head -1; "
       f"{CURL} --noproxy '*' https://api.anthropic.com/ 2>&1; echo \" rc=$?\"; "
       + (f"{CURL} -x {site} https://api.anthropic.com/ 2>&1; echo \" rc=$?\"; " if site else "")
       + f"{CURL} -x http://127.0.0.1:3128 https://api.anthropic.com/ 2>&1; echo \" rc=$?\"")
with open(os.path.join(proj, "job.sh"), "w") as fh:
    fh.write("#!/bin/bash\n" + job + "\n")
code, out, err = box(f"{CURL} https://api.anthropic.com/v1/models; echo \" box-rc=$?\"; "
                     "sbatch --wait -o job-out.txt job.sh; echo wait=$?; sleep 15; cat job-out.txt")
after = out.split("wait=", 1)[-1]
report("with Slurm access the box still reaches the allowed host, and the box of its job has no network, no "
       "proxy variables and no relay", "box-rc=0" in out and "rc=0" not in after.replace("box-rc=0", "")
       and "No such file" in after and "proxy-variables=0" in after, out + "\n" + err[-300:])

# walls killed: the relay ends by its pipe, the box by the guard
proc = subprocess.Popen([w, "run", "--no-host-path", "--", "bash", "-c", "echo $$ > inbox.pid; sleep 300"], cwd=proj,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
relays = []
for _ in range(150):
    relays = relays_of(proc.pid)
    if relays and os.path.exists(os.path.join(proj, "inbox.pid")):
        break
    time.sleep(0.2)
children = [int(p) for p in subprocess.run(["ps", "-o", "pid=", "--ppid", str(proc.pid)], capture_output=True,
                                           text=True).stdout.split()]
os.kill(proc.pid, signal.SIGKILL)
proc.wait()
for _ in range(100):
    if not any(alive(p) for p in [*relays, *children]):
        break
    time.sleep(0.2)
left = [p for p in [*relays, *children] if alive(p)]
report("walls killed with KILL: the relay and the box are gone a few seconds later",
       bool(relays) and not left, f"relay processes seen: {len(relays)}; left: {left}")
folders = [n for n in os.listdir(os.environ.get("TMPDIR") or "/tmp") if n.startswith("walls-net-")]
print(f"       relay folders left in the temporary folder: {len(folders)} (one is expected after the KILL)", flush=True)

print(f"       connections that reached the host's listener: {len(reached)}")
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
