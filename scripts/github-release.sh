#!/usr/bin/env bash
#
# Release the version in pyproject.toml: make the release and its tag on
# GitHub, which starts the workflows that build and upload the packages.
#
# Nothing is released unless the commit checked out here is what GitHub has
# on main and the tests passed for it there. The tag is put on that commit
# by name: v0.4.27 came out with the code of 0.4.26, because a tag goes on
# whatever GitHub's main is at that moment.

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m' # No Color

fail() {
    echo -e "${RED}Not released: $1${NC}" >&2
    exit 1
}

cd "$(git rev-parse --show-toplevel)"
repo="munch-group/$(basename "$(python3 -c "
import re
print(re.search(r'^Repository = \"([^\"]+)\"', open('pyproject.toml').read(), re.M)[1])")")"

version=$(python3 scripts/check_release.py) || fail "see above."
tag="v$version"
commit=$(git rev-parse HEAD)

git diff --quiet HEAD || fail "there are changes that are not committed."
on_github=$(gh api "repos/$repo/commits/main" --jq .sha) || fail "GitHub did not say what is on main."
[ "$on_github" = "$commit" ] || fail "main on GitHub is at ${on_github:0:7}, and this checkout at ${commit:0:7}. Push first ('walls push main')."
if gh api "repos/$repo/git/ref/tags/$tag" > /dev/null 2>&1; then
    fail "$tag is on GitHub already. Raise the version with 'pixi run bump'."
fi

echo "Waiting for the tests of ${commit:0:7} on GitHub ..."
run=""
for _ in $(seq 30); do      # right after a push the run is not listed yet
    run=$(gh run list --repo "$repo" --workflow test.yml --commit "$commit" --limit 1 --json databaseId --jq '.[0].databaseId // empty')
    [ -n "$run" ] && break
    sleep 5
done
[ -n "$run" ] || fail "GitHub has not run the tests for this commit."
gh run watch "$run" --repo "$repo" --exit-status > /dev/null || fail "the tests did not pass: gh run view $run --log-failed"

case "$version" in
    *rc*) kind=(--prerelease --latest=false) ;;
    *) kind=(--latest) ;;
esac
gh release create "$tag" --repo "$repo" --target "$commit" "${kind[@]}" --title "$tag" --notes "" \
    || fail "GitHub did not take the release."
echo -e "${GREEN}Released version $tag${NC}"
