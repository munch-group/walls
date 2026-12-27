"""The shell function ``git`` that ``walls setup`` offers: a guard for walled repositories on the host."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import cli
from walls import shellalias as A
from walls import walled as W
from walls.cli import walls

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.org", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home of the test's own with bash as the shell, a walled repository and one that is not walled."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("WALLS_BOX", raising=False)
    monkeypatch.delenv("GIT_PAGER", raising=False)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    for name in ("walled", "plain"):
        repo = tmp_path / name
        (repo / "sub").mkdir(parents=True)
        (repo / "f").write_text("one\n")
        for args in (["init", "--quiet", "-b", "main"], ["add", "-A"], ["commit", "--quiet", "-m", "first"]):
            subprocess.run(["git", *args], cwd=repo, check=True)
        # what a box could have written: a hook, a monitor, a pager and an alias that run a program of its own
        ran = tmp_path / f"ran-{name}"
        hook = repo / ".git" / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\necho hook >> {ran}\n")
        hook.chmod(0o755)
        monitor = repo / "monitor.sh"
        monitor.write_text(f"#!/bin/sh\necho monitor >> {ran}\n")
        monitor.chmod(0o755)
        with open(repo / ".git" / "config", "a") as config:
            config.write(f'[core]\n\tfsmonitor = {monitor}\n\tpager = "echo pager >> {ran}; cat"\n'
                         f'[alias]\n\tst = "!echo alias >> {ran}"\n')
    W.add(tmp_path / "walled", "folder")
    monkeypatch.chdir(tmp_path / "walled")
    monkeypatch.setattr(A, "guard_available", lambda: True)
    return home


def bash(tmp_path: Path, line: str, cwd: str = "walled") -> subprocess.CompletedProcess:
    """Run *line* in bash with the function ``git`` defined, in the repository *cwd*."""
    script = tmp_path / "guard.sh"
    script.write_text(A.git_block())
    return subprocess.run(["bash", "-c", f'source "{script}"; {line}'], cwd=tmp_path / cwd, text=True,
                          capture_output=True)


def ran(tmp_path: Path, name: str = "walled") -> str:
    path = tmp_path / f"ran-{name}"
    return path.read_text() if path.exists() else ""


def test_in_a_walled_repository_what_would_run_the_box_s_programs_is_refused(home: Path, tmp_path: Path) -> None:
    for line in ("git pull", "git fetch origin", "git checkout -b other", "git commit -m x --allow-empty",
                 "git st", "git -c a.b=c push", "git branch -D main", "git branch new", "git config user.name x",
                 "git remote show origin", "cd sub && git switch -c other", f"git -C {tmp_path}/walled checkout -b o",
                 f"cd / && git --git-dir={tmp_path}/walled/.git gc"):
        out = bash(tmp_path, line)
        assert out.returncode == 1 and "was not run: a walls box can write " + str(tmp_path / "walled") in out.stderr, line
        assert "walls push BRANCH" in out.stderr and "walls fetch [BRANCH]" in out.stderr and out.stdout == ""
    assert "git pull was not run" in bash(tmp_path, "git pull").stderr
    assert "command git pull ..." in bash(tmp_path, "git pull").stderr
    assert ran(tmp_path) == ""                                         # nothing of the box's was run
    assert subprocess.run(["git", "branch", "--list"], cwd=tmp_path / "walled", capture_output=True,
                          text=True, env={**os.environ, "GIT_PAGER": "cat"}).stdout.split() == ["*", "main"]


def test_what_only_reads_is_run_without_the_box_s_monitor_pager_and_hooks(home: Path, tmp_path: Path) -> None:
    (tmp_path / "walled" / "f").write_text("two\n")
    out = bash(tmp_path, "git status --short")
    assert out.returncode == 0 and " M f" in out.stdout
    assert "+two" in bash(tmp_path, "git diff").stdout
    assert "first" in bash(tmp_path, "git log --oneline").stdout
    assert "first" in bash(tmp_path, "cd sub && git -c color.ui=never show --stat HEAD").stdout
    assert "two" in bash(tmp_path, "git blame f").stdout                 # the changed line, not committed yet
    assert bash(tmp_path, "git branch").stdout.split() == ["*", "main"]
    assert bash(tmp_path, "git branch --show-current").stdout.strip() == "main"
    assert bash(tmp_path, "git rev-parse --abbrev-ref HEAD").stdout.strip() == "main"
    assert bash(tmp_path, "git symbolic-ref HEAD").stdout.strip() == "refs/heads/main"
    assert bash(tmp_path, "git config core.bare").stdout.strip() == "false"
    assert bash(tmp_path, "git remote -v").returncode == 0
    assert ran(tmp_path) == ""
    # the same without the function does run what the box set: the test would notice a guard that guards nothing
    # (git 2.56 runs no monitor on NFS unless told to)
    subprocess.run(["git", "-c", "fsmonitor.allowRemote=true", "status", "--short"], cwd=tmp_path / "walled",
                   capture_output=True)
    assert "monitor" in ran(tmp_path)


def test_elsewhere_and_past_the_function_git_is_as_before(home: Path, tmp_path: Path, monkeypatch) -> None:
    out = bash(tmp_path, "git checkout --quiet -b other && git branch --show-current", cwd="plain")
    assert out.returncode == 0 and out.stdout.strip() == "other" and "hook" in ran(tmp_path, "plain")
    out = bash(tmp_path, "command git checkout --quiet -b other && command git branch --show-current")
    assert out.returncode == 0 and out.stdout.strip() == "other" and "hook" in ran(tmp_path)
    assert bash(tmp_path, "git --version").stdout.startswith("git version")
    assert bash(tmp_path, "cd / && git status").returncode != 0 and "was not run" not in bash(tmp_path, "cd / && git status").stderr
    # a repository in a folder below a walled one is the box's too; one that only holds a walled folder is not
    inner = tmp_path / "walled" / "sub" / "inner"
    inner.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=inner, check=True)
    assert "was not run" in bash(tmp_path, "cd sub/inner && git commit --allow-empty -m x").stderr
    W.add(tmp_path / "plain" / "sub", "folder")
    assert bash(tmp_path, "cd sub && git commit --quiet --allow-empty -m x", cwd="plain").returncode == 0
    monkeypatch.setenv("WALLS_BOX", "1")                               # in a box the function steps aside
    assert bash(tmp_path, "git commit --quiet --allow-empty -m x").returncode == 0


def setup(monkeypatch, *args: str, input: str | None = None, terminal: bool = False):
    monkeypatch.setattr(cli, "_at_terminal", lambda: terminal)
    return CliRunner().invoke(walls, ["setup", "--no-image", "--no-claude", "--network", "own", *args], input=input)


def test_setup_adds_the_function_once_asks_at_a_terminal_and_leaves_an_alias(home: Path, monkeypatch) -> None:
    rc = home / ".bashrc"
    rc.write_text("export EDITOR=vi\n")
    out = setup(monkeypatch)                                           # nobody to ask, nothing said
    assert out.exit_code == 0 and A.GIT_BEGIN not in rc.read_text()
    out = setup(monkeypatch, input="\n", terminal=True)                # asked: Enter is no
    assert "It is a help against a slip, not a wall." in out.output and "Not added." in out.output
    assert A.GIT_BEGIN not in rc.read_text()
    out = setup(monkeypatch, "--yes")
    assert out.exit_code == 0 and "added the function 'git' to" in out.output
    text = rc.read_text()
    assert text.startswith("export EDITOR=vi\n\n" + A.GIT_BEGIN) and text.endswith(A.GIT_END + "\n")
    assert A.BEGIN not in text                                         # the function claude is its own matter
    setup(monkeypatch, "--yes")
    assert rc.read_text() == text                                      # only once
    assert subprocess.run(["bash", "-n", str(rc)]).returncode == 0
    rc.write_text(text.replace("return 1\n}", "return 2\n}"))          # changed by hand: kept, unless said
    out = setup(monkeypatch, "--yes")
    assert "left as it is. 'walls setup --git-guard' writes it anew." in out.output and "return 2" in rc.read_text()
    setup(monkeypatch, "--git-guard")
    assert rc.read_text() == text
    rc.write_text("alias git='git --no-pager'\n")
    out = setup(monkeypatch, "--yes")
    assert "has an alias 'git' of your own" in out.output and A.GIT_BEGIN not in rc.read_text()
    rc.write_text("")
    setup(monkeypatch, "--yes", "--no-git-guard")
    assert rc.read_text() == ""
