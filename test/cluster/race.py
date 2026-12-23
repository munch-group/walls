"""One host's part of the check that race.sh makes (start that, not this).

Two or more hosts try to make the claim of the same folders at the same moments.

Usage: race.py ROLE BASE N START TEXT [HOLD]

Each folder BASE/<i> is tried at START + i * 0.02 s (epoch seconds), and up
to 0.008 s later by chance, so that no host is always the first.  The
results go to BASE/result-ROLE.json.  With HOLD, the ledger lock of BASE is
then held for HOLD seconds (BASE/held-ROLE marks the time).
"""
import json
import random
import socket
import sys
import time
from pathlib import Path

from walls import broker as B

role, base, n, start, text = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
hold = float(sys.argv[6]) if len(sys.argv) > 6 else 0.0
late = time.time() - start
won = []
for i in range(n):
    delay = start + i * 0.02 + random.uniform(0, 0.008) - time.time()
    if delay > 0:
        time.sleep(delay)
    try:
        won.append(B.create_claim(base / str(i), text))
    except OSError as exc:
        won.append(repr(exc))
(base / f"result-{role}.json").write_text(json.dumps(
    {"host": socket.gethostname(), "late_by": late, "text": text, "won": won}))
if hold:
    with B.ledger_lock(base):
        (base / f"held-{role}").write_text(str(time.time()))
        time.sleep(hold)
    (base / f"released-{role}").write_text(str(time.time()))
