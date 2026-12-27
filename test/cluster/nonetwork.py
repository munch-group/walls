#!/usr/bin/env python3
"""A box without network, and a relay to one place through a socket file (plan B7).

    python test/cluster/nonetwork.py DIR [--no-private-pid] [--ask-proxy]

DIR is a fresh folder made by ``setup.sh``.  Feasibility only: nothing of
this is built into walls yet.  The box is started with ``--net --network
none`` through ``apptainer.extra_args``.  A relay run by this script on the
host listens on a socket file in a folder of its own under ``TMPDIR`` and
copies bytes to the site's proxy (or, without a proxy, has nothing to copy
to and the case is skipped).  In the box, a few lines of Python listen on
``127.0.0.1`` and copy to the socket file, and ``curl`` uses that as its
proxy for one address, ``https://api.anthropic.com``.

``--ask-proxy`` also sends one ``CONNECT`` each for ``github.com:443`` and
``github.com:22`` to the proxy from the host (decision D14(b)), nothing else.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit

directory = os.path.realpath(sys.argv[1])
flags = [a for a in sys.argv[2:] if a != "--ask-proxy"]
ask_proxy = "--ask-proxy" in sys.argv
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
URL = "https://api.anthropic.com"
results = []


def walls(*args):
    return subprocess.run([w, *args], cwd=proj, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=600)


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-500:])


def pipe(a: socket.socket, b: socket.socket) -> None:
    """Copy bytes from *a* to *b* until *a* ends."""
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def relay(listener: socket.socket, host: str, port: int) -> None:
    """Accept connections on the socket file and copy each to host:port."""
    while True:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        try:
            up = socket.create_connection((host, port), timeout=20)
        except OSError:
            conn.close()
            continue
        threading.Thread(target=pipe, args=(conn, up), daemon=True).start()
        threading.Thread(target=pipe, args=(up, conn), daemon=True).start()


r = walls("config", "add", "apptainer.extra_args", "--global", "--", "--net", "--network", "none")
if r.returncode != 0:
    print(r.stdout + r.stderr)
    sys.exit(2)

look = ("(echo > /dev/tcp/127.0.0.1/1) 2>&1 | grep -q refused && echo lo-up; "
        f"curl -sS -o /dev/null -w '%{{http_code}}\\n' --max-time 8 --noproxy '*' {URL} 2>/dev/null | tail -1; "
        f"curl -sS -o /dev/null -w '%{{http_code}}\\n' --max-time 8 {URL} 2>/dev/null | tail -1; echo started")
r = walls("run", *flags, "--no-host-path", "--", "bash", "-c", look)
lines = r.stdout.split()
report("--net --network none without root: the box starts, lo is up, nothing outside is reached",
       lines[-1:] == ["started"] and lines[:3] == ["lo-up", "000", "000"], r.stdout + r.stderr[-300:])

proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or ""
target = urlsplit(proxy if "//" in proxy else "//" + proxy)
if not target.hostname:
    print("skip the relay: no proxy configured on this host to copy to")
else:
    run = tempfile.mkdtemp(prefix="walls-relay-", dir=os.environ.get("TMPDIR") or None)
    os.chmod(run, 0o700)
    path = os.path.join(run, "relay.sock")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    listener.listen(8)
    threading.Thread(target=relay, args=(listener, target.hostname, target.port or 3128), daemon=True).start()
    inside = f'''
import socket, subprocess, sys, threading
def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except OSError: pass
    finally:
        for s in (a, b):
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", 0)); srv.listen(8); port = srv.getsockname()[1]
def serve():
    while True:
        c, _ = srv.accept()
        u = socket.socket(socket.AF_UNIX); u.connect({path!r})
        threading.Thread(target=pipe, args=(c, u), daemon=True).start()
        threading.Thread(target=pipe, args=(u, c), daemon=True).start()
threading.Thread(target=serve, daemon=True).start()
out = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{{http_code}}", "--max-time", "20",
                      "--proxy", f"http://127.0.0.1:{{port}}", {URL!r}], capture_output=True, text=True)
print("relayed", out.stdout, out.stderr[-200:])
out = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{{http_code}}", "--max-time", "8", "--noproxy", "*",
                      {URL!r}], capture_output=True, text=True)
print("direct", out.stdout)
'''
    for how in ("--ro", "--rw"):
        r = walls("run", *flags, "--no-host-path", how, run, "--", "python3", "-c", inside)
        report(f"a relay through a socket file in a folder mounted {how[2:]}: the one address is reached, nothing else",
               "relayed 404" in r.stdout and "direct 000" in r.stdout, r.stdout + r.stderr[-300:])
    listener.close()
    os.unlink(path)
    os.rmdir(run)

if ask_proxy and target.hostname:
    for dest in ("github.com:443", "github.com:22"):
        try:
            s = socket.create_connection((target.hostname, target.port or 3128), timeout=15)
            s.sendall(f"CONNECT {dest} HTTP/1.1\r\nHost: {dest}\r\n\r\n".encode())
            answer = s.recv(200).split(b"\r\n")[0].decode("ascii", "replace")
            s.close()
        except OSError as exc:
            answer = f"no answer: {exc}"
        print(f"proxy, CONNECT {dest}: {answer}")

print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
