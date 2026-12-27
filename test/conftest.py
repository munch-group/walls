"""Shared test setup."""

from __future__ import annotations

import os
import signal

import pytest

from walls import selfcheck

# The tests may run in a walls box (Claude working on walls does): what walls set there for the box is not
# what a host has.  Taken away before any test, so that programs the tests start do not see it either.
for _name in list(os.environ):
    if _name == "WALLS_BOX" or _name.startswith(("APPTAINER", "SINGULARITY")) or (
            os.environ[_name].startswith(("/walls/", "walls-relay"))):
        del os.environ[_name]
os.environ["PATH"] = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep)
                                     if not d.startswith("/walls/"))

# A shell starts a job in the background with Ctrl-C ignored, and every program the tests start would inherit that.
for _signal in (signal.SIGINT, signal.SIGQUIT):
    if signal.getsignal(_signal) is signal.SIG_IGN:
        signal.signal(_signal, signal.default_int_handler if _signal == signal.SIGINT else signal.SIG_DFL)


@pytest.fixture(autouse=True)
def _walls_runs_from_the_repository(monkeypatch):
    """Switch off the check that walls is not installed where a box can write.

    The tests run walls from this repository, with the repository as the
    current folder: by the rule under test in ``test_selfcheck.py`` that is
    an installation a box could change.  Tests of the check switch it on.
    """
    monkeypatch.setattr(selfcheck, "ENFORCED", False)


@pytest.fixture(autouse=True)
def _the_menu_runs_in_a_box_too(monkeypatch):
    """`walls permissions` refuses to run in a walls box; the tests change settings of their own only."""
    from walls import menu

    monkeypatch.setattr(menu, "BOX_INFO", "/nonexistent")


@pytest.fixture(autouse=True)
def _the_input_of_a_test_ends(monkeypatch):
    """Under click 8.1 (Python 3.9) a prompt of ``CliRunner`` got ``""`` for ever when the input was used up.

    From click 8.2 on it is the end of the input, as at a terminal: so it is here for 8.1 too.
    """
    from click import testing

    if hasattr(testing, "StreamMixer"):                           # click 8.2 and later
        return

    class Stream(testing._NamedTextIOWrapper):
        def readline(self, *args):
            line = super().readline(*args)
            if not line and self.name == "<stdin>":
                raise EOFError
            return line

    monkeypatch.setattr(testing, "_NamedTextIOWrapper", Stream)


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
