#!/bin/bash
# Run the checks of this folder for real: several Slurm jobs side by side, and
# the front end's own checks here. Start it on the front end, in tmux.
#
#   test/cluster/all.sh DIR [LANE ...]      (default: every lane below)
#
# DIR must not exist yet: each check gets a fresh folder in it, made by setup.sh.
# The output of each check is in LOGS (default: cluster-logs-<name of DIR> in the
# current folder), and summary.log there has one line for each.
# ACCOUNT, PYTHON and OLD (the commit upgrade.py submits its job with) can be
# set in the environment.
#
# Checks that submit jobs with the same ledger numbers are in the same lane:
# they find and cancel their jobs by those numbers.
# Left out: images.py, ownhome.py, setupnet.py, sharedpid.py (run 2026-12-29),
# pushkinds.py (needs no box and no cluster), nonetwork.py, proxy.py, held.py,
# race.sh and listeners.py (they look at the cluster, not at what walls does).
set -u
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../.." && pwd)
export PYTHON=${PYTHON:-$repo/.pixi/envs/default/bin/python}
ACCOUNT=${ACCOUNT:-xy-drive}
OLD=${OLD:-4dcc3cf}      # walls 0.5.1

# lane | minutes | checks (a name, then arguments after ':')
lanes="boxes|120|terminal mounts hostprograms selfinstall pathparents usual ending:pid sharedhost:pid sciencehosts presets:python:conda
jobs|90|nonetjob foldernet relay info proxyjob group
review|150|perfolder untried upgrade review3
limits|100|twoledgers limits
dead|60|deadbroker
front|0|terminal:--no-private-pid hostprograms:--no-private-pid ending untried:srunpty requeue menukeys"

checks_of() { printf '%s\n' "$lanes" | awk -F'|' -v l="$1" '$1 == l { print $3 }'; }
minutes_of() { printf '%s\n' "$lanes" | awk -F'|' -v l="$1" '$1 == l { print $2 }'; }

run_lane() {      # the checks of one lane, one after the other
    local lane=$1 item name dir log code began
    for item in $(checks_of "$lane"); do
        name=${item%%:*}
        local args=()
        [ "$item" = "$name" ] || IFS=: read -r -a args <<< "${item#*:}"
        dir=$DIR/$lane-$name
        log=$LOGS/$lane-$name.log
        local first=("$dir")
        case $name in
            twoledgers) first=("$dir" "$dir-b") ;;
            upgrade)    first=("$dir" "$DIR/old/src" "$repo/src") ;;
            info)       [ -d "${CLAUDE_HOME:-}/.local/share/claude/versions" ] && first=("$dir" "$CLAUDE_HOME") ;;
        esac
        began=$SECONDS
        timeout -k 30 4500 "$PYTHON" "$here/$name.py" "${first[@]}" ${args[@]+"${args[@]}"} < /dev/null > "$log" 2>&1
        code=$?
        printf '%-6s %-13s exit %-3s %5d s   %s\n' "$lane" "$name" "$code" $((SECONDS - began)) \
            "$(tail -n 1 "$log" | cut -c1-80)" | tee -a "$LOGS/summary.log"
    done
}

if [ "${1:-}" = --lane ]; then      # started by srun below
    run_lane "$2"
    exit 0
fi

[ $# -ge 1 ] || { sed -n '2,12p' "$0"; exit 2; }
DIR=$(realpath -m "$1"); shift
[ -e "$DIR" ] && { echo "$DIR exists; name a new folder" >&2; exit 2; }
[ -x "$PYTHON" ] || { echo "no Python at $PYTHON" >&2; exit 2; }
command -v srun > /dev/null || { echo "no srun: start this on the front end" >&2; exit 2; }
LOGS=$(realpath -m "${LOGS:-cluster-logs-$(basename "$DIR")}")
wanted=${*:-boxes jobs review limits dead front}
for lane in $wanted; do
    [ -n "$(checks_of "$lane")" ] || { echo "no lane named $lane" >&2; exit 2; }
done
mkdir -p "$DIR" "$LOGS" || exit 1
: > "$LOGS/summary.log"
# a box home with Claude Code, for info.py (only its .local is read): that of this repository's boxes
CLAUDE_HOME=${CLAUDE_HOME:-$HOME/.walls/homes/$(PYTHONPATH=$repo/src "$PYTHON" -P -c \
    'import sys; from walls.walled import scratch_name; print(scratch_name(sys.argv[1]))' "$repo")}
export DIR LOGS CLAUDE_HOME

for lane in $wanted; do
    for item in $(checks_of "$lane"); do
        name=${item%%:*}
        "$here/setup.sh" "$DIR/$lane-$name" > /dev/null || exit 1
        [ "$name" != twoledgers ] || "$here/setup.sh" "$DIR/$lane-$name-b" > /dev/null || exit 1
        if [ "$name" = upgrade ]; then
            mkdir -p "$DIR/old" && git -C "$repo" archive "$OLD" src | tar -x -C "$DIR/old" || exit 1
        fi
    done
done
echo "logs: $LOGS"
for lane in $wanted; do
    [ "$lane" != front ] || continue
    srun -A "$ACCOUNT" -t "$(minutes_of "$lane")" --mem 8g -J "walls-$lane" \
        bash "$here/all.sh" --lane "$lane" < /dev/null &
done
case " $wanted " in *" front "*) run_lane front ;; esac
wait
echo; echo "== all lanes ended =="; sort "$LOGS/summary.log"
