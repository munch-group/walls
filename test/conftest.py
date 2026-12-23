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


@pytest.fixture(autouse=True)
def _setup_does_not_probe_the_host(monkeypatch):
    """`walls setup` asks the host whether a box can have its own process list; a test says so itself."""
    from walls import cli

    monkeypatch.setattr(cli, "private_pid_supported", lambda: True)


@pytest.fixture(autouse=True)
def _setup_leaves_the_shell_alone(monkeypatch):
    """`walls setup` offers a shell function where there is Slurm; a test of that says so itself."""
    from walls import shellalias

    monkeypatch.setattr(shellalias, "available", lambda: False)
    monkeypatch.setattr(shellalias, "guard_available", lambda: False)


@pytest.fixture(autouse=True)
def _nobodys_own_identity(monkeypatch):
    """The name and email in the git settings of whoever runs the tests are not read (see ``test_identity.py``)."""
    from walls import identity

    monkeypatch.setattr(identity, "read", lambda *a, **kw: identity.Identity(why="not read in the tests"))
