"""``walls setup`` and the shell function ``claude`` in ``~/.bashrc``."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import cli
from walls import shellalias as A
from walls.cli import walls


#: In a stand-in for a program: 'walls claude prepare' has nothing to ask, or, with STOPPED, was stopped with Ctrl-C.
PREPARED = '[ "$1 $2" = "claude prepare" ] && { [ "$*" = "claude prepare --once" ] && exit ${STOPPED:-0}; exit 9; }\n'


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home of the test's own on a host with Slurm, with bash as the shell."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("WALLS_BOX", raising=False)
    monkeypatch.chdir(proj)
    monkeypatch.setattr(A, "available", lambda: True)
    return home


def setup(monkeypatch, *args: str, input: str | None = None, terminal: bool = False):
    monkeypatch.setattr(cli, "_at_terminal", lambda: terminal)
    return CliRunner().invoke(walls, ["setup", "--no-image", "--no-claude", "--network", "own", *args], input=input)


def test_yes_adds_the_function_without_asking_and_only_once(home: Path, monkeypatch) -> None:
    rc = home / ".bashrc"
    rc.write_text("export EDITOR=vi")                                 # no newline at its end
    out = setup(monkeypatch, "--yes")
    assert out.exit_code == 0, out.output
    text = rc.read_text()
    assert text.startswith("export EDITOR=vi\n\n" + A.BEGIN + "\n") and text.endswith(A.END + "\n")
    assert "srun -t 7-00:00:00 " in text and "mem=(--mem-per-cpu 8G)" in text and " -A " not in text
    assert f"added the function 'claude' to {rc}" in out.output and "Add them to" not in out.output
    assert out.output.split("Done.")[1].split("\n")[2].strip() == "claude"       # how to start it, from now on
    again = setup(monkeypatch, "--yes")
    assert rc.read_text() == text and "added the function" not in again.output   # there already: nothing said
    assert subprocess.run(["bash", "-n", str(rc)]).returncode == 0               # bash takes the file


def test_the_function_knows_where_it_is_run(home: Path, tmp_path: Path) -> None:
    (home / ".bashrc").write_text(A.block("08:00:00", "4g", "proj-1"))
    bin = tmp_path / "bin"
    bin.mkdir()
    for name in ("srun", "walls", "claude"):
        (bin / name).write_text(f'#!/bin/sh\n{PREPARED}echo {name} "$@"\n')
        (bin / name).chmod(0o755)

    def typed(**env: str) -> str:
        return subprocess.run(["bash", "--norc", "-c", f"source {home}/.bashrc; cd /tmp; claude --continue 'a b'"],
                              env={"PATH": f"{bin}:/usr/bin:/bin", "HOME": str(home), **env},
                              capture_output=True, text=True).stdout.strip()

    front = typed()
    assert front.startswith("srun -t 08:00:00 --mem-per-cpu 4g -A proj-1 -J claude-tmp-20")
    assert front.endswith("--pty walls run -- claude --continue a b")
    assert typed(SLURM_JOB_ID="7") == "walls run -- claude --continue a b"            # in a job: a box, no second job
    assert typed(STOPPED="1") == typed(STOPPED="1", SLURM_JOB_ID="7") == ""            # stopped at a question: no box
    assert typed(WALLS_BOX="1", SLURM_JOB_ID="7") == "claude --continue a b"      # in a box: the box's own


@pytest.mark.parametrize("typed, srun, claude", [
    ("", "--mem-per-cpu|8G|{J}", ""),
    ("--continue 'a b'", "--mem-per-cpu|8G|{J}", "--continue|a b"),
    ("-c 4 -A 'x y' -- --continue", "--mem-per-cpu|8G|{J}|-c|4|-A|x y", "--continue"),
    ("--mem 32G --", "{J}|--mem|32G", ""),
    ("--mem-per-gpu=9G -- hi", "{J}|--mem-per-gpu=9G", "hi"),
    ("mcp add x -- npx y", "--mem-per-cpu|8G|{J}", "mcp|add|x|--|npx|y"),     # the -- is claude's own
    ("-- -p -- '-text'", "--mem-per-cpu|8G|{J}", "-p|--|-text"),
    ("'fix -- this'", "--mem-per-cpu|8G|{J}", "fix -- this"),
])
def test_options_for_srun_stand_before_two_dashes(home: Path, tmp_path: Path, typed: str, srun: str,
                                                  claude: str) -> None:
    (home / ".bashrc").write_text(A.block())
    bin = tmp_path / "bin"
    bin.mkdir()
    for name in ("srun", "walls", "claude"):
        (bin / name).write_text(f"#!/bin/bash\n{PREPARED}printf %s {name}; printf '|%s' \"$@\"\n")
        (bin / name).chmod(0o755)

    def run(**env: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "--norc", "-c", f"source {home}/.bashrc; cd /tmp; claude {typed}"],
                              env={"PATH": f"{bin}:/usr/bin:/bin", "HOME": str(home), **env},
                              capture_output=True, text=True)

    said = re.sub(r"-J\|claude-tmp-[0-9:-]+", "{J}", run().stdout)
    tail = f"|{claude}" if claude else ""
    assert said == f"srun|-t|7-00:00:00|{srun}|--pty|walls|run|--|claude{tail}"
    in_job = run(SLURM_JOB_ID="7")
    assert in_job.stdout == f"walls|run|--|claude{tail}"
    assert ("not used" in in_job.stderr) == (typed.startswith("-") and " --" in typed and not typed.startswith("-- "))
    in_box = run(WALLS_BOX="1").stdout.split("|")
    assert in_box[0] == "claude" and ("--" in in_box) == ("-- " in typed + " " and "'fix" not in typed)


def test_a_person_is_asked_with_no_as_the_default_and_for_the_job(home: Path, monkeypatch) -> None:
    rc = home / ".bashrc"
    out = setup(monkeypatch, input="\n", terminal=True)
    assert "These lines would be added:" in out.output and "claude() {" in out.output and "Add them to" in out.output
    assert "Not added. To add it later: walls setup --alias" in out.output and not rc.exists()
    assert "walls run -- claude" in out.output.split("Done.")[1]
    # yes, then a time Slurm would not take: all three are asked once more
    out = setup(monkeypatch, input="y\n$(reboot)\n\n\n12:00:00\n16G\nmy-project\n", terminal=True)
    assert "is not a time as Slurm writes it" in out.output and "reboot" not in rc.read_text()
    assert "srun -t 12:00:00 " in rc.read_text() and "mem=(--mem-per-cpu 16G)" in rc.read_text()
    assert " -A my-project \\\n" in rc.read_text()
    # other lines than this version writes: with --yes left as they are, with --alias written anew
    out = setup(monkeypatch, "--yes")
    assert "left as it is. 'walls setup --alias' writes it anew." in out.output and "12:00:00" in rc.read_text()
    out = setup(monkeypatch, input="\n", terminal=True)
    assert "Replace the lines in" in out.output and "12:00:00" in rc.read_text()
    out = setup(monkeypatch, "--alias")
    assert "7-00:00:00" in rc.read_text() and rc.read_text().count(A.BEGIN) == 1


def test_where_it_is_not_added(home: Path, monkeypatch) -> None:
    rc = home / ".bashrc"
    assert setup(monkeypatch).exit_code == 0 and not rc.exists()                 # nobody to ask, nothing said
    assert setup(monkeypatch, "--yes", "--no-alias").exit_code == 0 and not rc.exists()
    monkeypatch.setenv("WALLS_BOX", "1")                                         # in a box
    assert setup(monkeypatch, "--yes").exit_code == 0 and not rc.exists()
    monkeypatch.delenv("WALLS_BOX")
    rc.write_text("alias claude='srun --pty walls run -- claude'\n")                 # an alias of the person's own
    out = setup(monkeypatch, "--yes")
    assert "has an alias 'claude' of your own" in out.output and A.BEGIN not in rc.read_text()
    rc.unlink()
    monkeypatch.setenv("SHELL", "/bin/zsh")                                      # another shell: shown, not written
    out = setup(monkeypatch, "--yes")
    assert "claude() {" in out.output and "only for bash" in out.output and not rc.exists()
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(A, "available", lambda: False)                           # no Slurm here
    out = setup(monkeypatch, "--alias")
    assert "there is no srun here" in out.output and not rc.exists()


def test_a_bashrc_that_is_a_link_stays_one(home: Path, tmp_path: Path, monkeypatch) -> None:
    real = tmp_path / "dotfiles" / "bashrc"
    real.parent.mkdir()
    real.write_text("# mine\n")
    (home / ".bashrc").symlink_to(real)
    assert setup(monkeypatch, "--yes").exit_code == 0
    assert (home / ".bashrc").is_symlink() and A.BEGIN in real.read_text() and real.read_text().startswith("# mine\n\n")


def test_values_for_the_file_are_checked() -> None:
    for time, memory, account in (("1h; rm -rf ~", "8G", ""), ("08:00:00", "8G`id`", ""), ("08:00:00", "8G", "a b"),
                                  ("08:00:00", "8G", "$(id)"), ("", "8G", "")):
        with pytest.raises(A.AliasError):
            A.block(time, memory, account)
    assert "-A my.proj-1" in A.block("1-12:00:00", "500M", "my.proj-1")
