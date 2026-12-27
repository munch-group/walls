#!/usr/bin/env python3
"""Which proxy variables a host and a box have, and what reaches the internet (plan B5).

    python test/cluster/proxy.py DIR [--no-private-pid]

DIR is a folder made by ``setup.sh``.  Run it on the front end, and on a
compute node through ``srun``.  It asks one address, ``https://api.anthropic.com``,
directly and through the configured proxy, on the host and in a box.  Only
the names of the variables and the proxy's host and port are printed: what
stands before an ``@`` in a value is never shown.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
flags = sys.argv[2:]
w = os.path.join(directory, "w")
proj = os.path.join(directory, "proj")
URL = "https://api.anthropic.com"
NAMES = [v for n in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy") for v in (n, n.upper())]

#: Run on the host and in the box: names, redacted values, and two requests.
LOOK = r'''
for n in http_proxy HTTP_PROXY https_proxy HTTPS_PROXY ftp_proxy FTP_PROXY all_proxy ALL_PROXY no_proxy NO_PROXY; do
  v=$(printenv "$n") || continue
  case "$n" in no_proxy|NO_PROXY) echo "var $n set" ;; *) echo "var $n=$(printf %s "$v" | sed -E 's#^([a-z]+://)?[^@/]*@#\1***@#')" ;; esac
done
if command -v curl >/dev/null; then
  echo "direct $(curl -sS -o /dev/null -w '%{http_code}' --max-time 20 --noproxy '*' URL 2>&1 | tail -1 | cut -c1-80)"
  echo "configured $(curl -sS -o /dev/null -w '%{http_code}' --max-time 20 URL 2>&1 | tail -1 | cut -c1-80)"
else
  echo "no curl"
fi
'''.replace("URL", URL)


def show(title: str, text: str) -> None:
    print(f"--- {title}")
    for line in text.strip().splitlines():
        if line.startswith(("var ", "direct ", "configured ", "no curl")):
            print("   " + re.sub(r"//[^@/\s]*@", "//***@", line))


print("host:", socket.gethostname().split(".")[0][:2] + "...")
show("host", subprocess.run(["bash", "-c", LOOK], capture_output=True, text=True, timeout=120).stdout)
box = subprocess.run([w, "run", *flags, "--no-host-path", "--", "bash", "-c", LOOK], cwd=proj, stdin=subprocess.DEVNULL,
                     capture_output=True, text=True, timeout=600)
show("box", box.stdout)
if "direct" not in box.stdout and "no curl" not in box.stdout:
    print("   the box did not run:", box.stderr.strip()[-300:])
