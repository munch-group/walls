"""Shared test setup."""

from __future__ import annotations

import pytest

from walls import selfcheck


@pytest.fixture(autouse=True)
def _walls_runs_from_the_repository(monkeypatch):
    """Switch off the check that walls is not installed where a box can write.

    The tests run walls from this repository, with the repository as the
    current folder: by the rule under test in ``test_selfcheck.py`` that is
    an installation a box could change.  Tests of the check switch it on.
    """
    monkeypatch.setattr(selfcheck, "ENFORCED", False)
