#!/usr/bin/env bash
#
# Push the current branch, by the way that is safe in this folder.
#
# Where walls boxes can write the folder, git push would run what a box put in
# .git/config and .git/hooks, with your login. There it is 'walls push', which
# shows what it sends and asks. Everywhere else it is git push, after a
# question (none with --yes).

set -euo pipefail

# Whether this repository lies in a folder that a walls box can write
# ('walls config walled' lists them, as "KIND  /PATH").
walled() {
    command -v walls > /dev/null || return 1
    local top line place list
    top=$(pwd -P)
    # when walls cannot say, 'walls push' is the safe way
    list=$(walls config walled 2> /dev/null) || return 0
    while IFS= read -r line; do
        case "$line" in */*) ;; *) continue ;; esac
        place="/${line#*/}"
        place="${place%  (missing)}"
        case "$top/" in "${place%/}"/*) return 0 ;; esac
    done <<< "$list"
    return 1
}

cd "$(git rev-parse --show-toplevel)"
branch=$(git branch --show-current)
if [ -z "$branch" ]; then
    echo "Not on a branch: nothing to push." >&2
    exit 1
fi
if [ "${WALLS_BOX:-}" = 1 ]; then
    echo "In a walls box: push with 'walls push $branch' in a terminal outside the box." >&2
    exit 1
fi
if walled; then
    exec walls push "$branch"
fi
if [ "${1:-}" != --yes ]; then
    read -r -p "Push $branch? [Y/n] " choice
    case "$choice" in n|N) exit 0 ;; esac
fi
git push
