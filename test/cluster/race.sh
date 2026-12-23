#!/bin/bash
# The claim of a job, and the lock of the ledger, across hosts. No box is started.
#
# Three processes, one here and two in an array job, try to claim the same 300
# folders at the same moments: each folder must have exactly one winner. Then one
# of the two holds the ledger lock for 90 s (a shared disk can show that late):
# this host must be refused it meanwhile, and get it afterwards.
#
# Usage: race.sh DIR [SECONDS] [EARLY]   (front end; one array job of two short tasks)
#   DIR      a folder that the compute nodes see too; each run makes its own in it
#   SECONDS  how long the job gets to start before the race begins (default 75).
#            A host that is "late by" more than 0 s came after it: use more.
#   EARLY    start here that many seconds earlier (the hosts' clocks and disks
#            differ; only if one of the three never wins; may be negative)
# PYTHON names the Python to use (default: python3), ACCOUNT the Slurm account
# (default: xy-drive; ACCOUNT= for that of the cluster). Works in a box with Slurm
# access too: the front end is then the node of the box.
set -eu
[ $# -ge 1 ] || { sed -n '9,18s/^# \{0,1\}//p' "$0" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
py=$(command -v "${PYTHON:-python3}")
export PYTHONPATH="$here/../../src"
n=300
mkdir -p "$1"
base=$(realpath "$1")/race-$(date +%s)
mkdir "$base"
for ((i = 0; i < n; i++)); do mkdir "$base/$i"; done
start=$(( $(date +%s) + ${2:-75} ))
printf -v node '%q ' "$py" -P "$here/race.py"
printf -v where '%q %q %q' "$base" "$n" "$start"
account=${ACCOUNT-xy-drive}
job=$(sbatch --parsable ${account:+-A "$account"} -J walls-race -t 10 -c 1 --mem 500M --array=0-1 \
  -o "$base/node-%a.log" --wrap "export PYTHONPATH=$(printf %q "$PYTHONPATH"); if [ \$SLURM_ARRAY_TASK_ID = 0 ]; then $node node0 $where 'started 111' 90; else $node node1 $where 'started 222'; fi")
echo "job $job, in $base, the race begins in $((start - $(date +%s))) s"
"$py" -P "$here/race.py" front "$base" "$n" "$(awk "BEGIN {printf \"%.4f\", $start - (${3:-0})}")" abandoned
status=0
"$py" -P - "$base" "$n" <<'PYEOF' || status=$?
import json, sys, time
from pathlib import Path
from walls import broker as B

base, n = Path(sys.argv[1]), int(sys.argv[2])
roles = ("front", "node0", "node1")


def wait_for(names, seconds):
    end = time.time() + seconds
    while not all((base / name).exists() for name in names):
        if time.time() > end:
            sys.exit(f"FAIL: no {', '.join(names)} after {seconds} s: did the job start? See {base}/node-*.log")
        time.sleep(0.5)
    time.sleep(0.5)             # written, not only made


wait_for([f"result-{r}.json" for r in roles], 120)
res = {r: json.loads((base / f"result-{r}.json").read_text()) for r in roles}
for r, d in res.items():
    print(r, d["host"], "late by %.2f s," % d["late_by"], "won", sum(1 for w in d["won"] if w is True),
          "errors", [w for w in d["won"] if not isinstance(w, bool)][:2])
bad = 0
for i in range(n):
    winners = [r for r, d in res.items() if d["won"][i] is True]
    claim = base / str(i) / "claim"
    text = claim.read_text().strip() if claim.exists() else None
    left = sorted(p.name for p in (base / str(i)).iterdir())
    if len(winners) != 1 or res[winners[0]]["text"] != text or left != ["claim"]:
        bad += 1
        print("MISMATCH", i, winners, text, left)
print("ok  " if not bad else "FAIL", "folders with one winner, its text in the claim and no other file:", n - bad, "of", n)
if len({d["host"] for d in res.values()}) < 2 or not all(True in d["won"] for d in res.values()):
    print("note: little was raced: all on one host, or one of the three never won. Try another SECONDS or EARLY.")

wait_for(["held-node0"], 80)
began = time.time()
try:
    with B.ledger_lock(base, wait=3):
        refused = False
except B.LockTimeout as exc:
    refused = True
    print("here, after %.1f s: the lock is held by %s" % (time.time() - began, exc))
print("ok  " if refused else "FAIL", "the lock is refused here while node0 holds it")
began = time.time()
got = False
try:
    with B.ledger_lock(base, wait=150):
        got = time.time() - float((base / "held-node0").read_text()) >= 89
        print("here: got it after %.1f s more" % (time.time() - began))
except B.LockTimeout as exc:
    print("here: still held by", exc)
print("ok  " if got else "FAIL", "the lock is given here once node0 has let go")
sys.exit(1 if bad or not refused or not got else 0)
PYEOF
cat "$base"/node-*.log 2>/dev/null | head -5
exit $status
