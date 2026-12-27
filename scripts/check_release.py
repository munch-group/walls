#!/usr/bin/env python3
"""Check that the version in pyproject.toml can be released: it has notes in CHANGELOG.md, and is the tag's.

Usage: check_release.py [TAG]

Prints the version.  Exits with 1, and says why, when something does not fit.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent


def problems(version: str, changelog: str, tag: Optional[str] = None) -> List[str]:
    """What stands in the way of releasing *version*.

    Parameters
    ----------
    version
        The version in ``pyproject.toml``.
    changelog
        The text of ``CHANGELOG.md``.
    tag
        The tag that is released, if there is one yet.
    """
    found = []
    if tag is not None and tag != f"v{version}":
        found.append(f"the tag is {tag}, but the version in pyproject.toml is {version}")
    # a release candidate may stand under the heading of the version it is a candidate for
    names = {version, re.sub(r"\.?rc\d+$", "", version)}
    notes = [part for part in re.split(r"^## ", changelog, flags=re.M)[1:] if part.split(None, 1)[0] in names]
    if not any(part.partition("\n")[2].strip() for part in notes):
        found.append(f"CHANGELOG.md has no notes under a heading '## {version}'")
    if re.search(r"^## Unreleased", changelog, flags=re.M | re.I):
        found.append("CHANGELOG.md still has a heading '## Unreleased'")
    return found


def main() -> int:
    """Check the files of this checkout."""
    match = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), flags=re.M)
    if match is None:
        print("pyproject.toml has no version", file=sys.stderr)
        return 1
    found = problems(match[1], (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"),
                     sys.argv[1] if len(sys.argv) > 1 else None)
    for line in found:
        print(line, file=sys.stderr)
    if not found:
        print(match[1])
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
