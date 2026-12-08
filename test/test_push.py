"""Tests for ``walls push``: pushing from a walled repository without running git in it."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import push as U
from walls.cli import walls

ENV = {"GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.org",
       "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@example.org"}


def git(cwd: Path, *args: str) -> str:
    """Run git in *cwd* as the box would, and return what it printed."""
    env = {**os.environ, **ENV, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    return subprocess.run(["git", "-c", "init.defaultBranch=main", *args], cwd=cwd, env=env, check=True,
                          stdout=subprocess.PIPE, text=True).stdout.strip()


def commit(repo: Path, name: str, text: str = "x", message: str | None = None) -> str:
    """Commit one file in *repo* and return the new commit."""
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", message or f"add {name}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A remote with one commit, a walled clone of it, and a walls home."""
    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "wallshome"))
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", str(remote))
    walled = tmp_path / "proj"
    git(tmp_path, "init", "--quiet", str(walled))
    first = commit(walled, "README", "hello")
    git(walled, "push", "--quiet", str(remote), "main")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    return {"remote": remote, "walled": walled, "first": first, "tmp": tmp_path}


def remote_tip(env: dict, branch: str) -> str:
    return git(env["remote"], "rev-parse", f"refs/heads/{branch}")


def test_setup_makes_a_bare_clone_outside_the_folder(env: dict) -> None:
    clone = U.setup(env["walled"], str(env["remote"]))
    assert clone == U.clone_path(env["walled"])
    assert str(clone).startswith(str(env["tmp"] / "wallshome" / "push"))
    assert (clone / "HEAD").exists() and not (clone / ".git").exists()
    assert U.remote_url(clone) == str(env["remote"])
    assert U.status(env["walled"]) == {"clone": str(clone), "url": str(env["remote"])}
    # again with the same remote is fine, with another it is refused
    assert U.setup(env["walled"], str(env["remote"])) == clone
    with pytest.raises(U.PushError, match="exists already"):
        U.setup(env["walled"], "git@example.org:other/repo.git")


def test_review_and_push_a_new_commit(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    tip = commit(env["walled"], "src/a.py")
    what = U.review(env["walled"], "main", tip[:8])
    assert what.tip == tip and what.remote_tip == env["first"] and not what.up_to_date
    assert [c.subject for c in what.commits] == ["add src/a.py"]
    assert what.files == ["src/a.py"] and what.sensitive == []
    U.push(env["walled"], what)
    assert remote_tip(env, "main") == tip
    assert U.review(env["walled"], "main").up_to_date


def test_a_new_branch_is_shown_against_the_remote(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    git(env["walled"], "checkout", "--quiet", "-b", "feature/x")
    commit(env["walled"], "one")
    tip = commit(env["walled"], "two")
    what = U.review(env["walled"], "feature/x")
    assert what.remote_tip is None and len(what.commits) == 2
    assert sorted(what.files) == ["one", "two"]
    U.push(env["walled"], what)
    assert remote_tip(env, "feature/x") == tip


def test_the_expected_commit_must_match(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    commit(env["walled"], "a")
    with pytest.raises(U.PushError, match="not at"):
        U.review(env["walled"], "main", "0123456789")
    with pytest.raises(U.PushError, match="at least 7"):
        U.review(env["walled"], "main", "abc")
    assert remote_tip(env, "main") == env["first"]


def test_rewritten_history_is_refused(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    git(env["walled"], "commit", "--quiet", "--amend", "-m", "rewritten")
    with pytest.raises(U.PushError, match="rewritten"):
        U.review(env["walled"], "main")


def test_what_is_pushed_is_what_was_shown(env: dict) -> None:
    """A commit made in the box after the review does not go along."""
    U.setup(env["walled"], str(env["remote"]))
    shown = commit(env["walled"], "a")
    what = U.review(env["walled"], "main")
    commit(env["walled"], "later")
    U.push(env["walled"], what)
    assert remote_tip(env, "main") == shown


def test_sensitive_paths_are_flagged() -> None:
    paths = [".github/workflows/ci.yml", "src/a.py", "sub/.envrc", ".claude/settings.json",
             "docs/github.md", ".vscode/tasks.json", ".gitmodules"]
    assert U.sensitive(paths) == [".github/workflows/ci.yml", "sub/.envrc", ".claude/settings.json",
                                  ".vscode/tasks.json", ".gitmodules"]


def test_text_from_the_box_cannot_drive_the_terminal(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    commit(env["walled"], "a", message="fine\x1b[2K\x1b[1Ahidden")
    what = U.review(env["walled"], "main")
    assert "\x1b" not in what.commits[0].subject and "hidden" in what.commits[0].subject


def test_hooks_and_settings_of_the_walled_repository_do_not_run(env: dict) -> None:
    """Nothing the box can plant in its repository is run by review or push."""
    U.setup(env["walled"], str(env["remote"]))
    walled, mark = env["walled"], env["tmp"] / "ran"
    planted = f"#!/bin/sh\ntouch {mark}\n"
    for hook in ("pre-push", "post-checkout", "reference-transaction", "pre-auto-gc", "post-rewrite",
                 "pre-receive", "update", "post-receive", "post-update", "pre-commit"):
        path = walled / ".git" / "hooks" / hook
        path.write_text(planted)
        path.chmod(0o755)
    tool = env["tmp"] / "tool.sh"
    tool.write_text(planted + 'exec "$@"\n')
    tool.chmod(0o755)
    commit(walled, "a")
    mark.unlink(missing_ok=True)  # the box's own commit ran its hooks; that is the box's business
    with open(walled / ".git" / "config", "a") as fh:
        fh.write(f"[core]\n\tfsmonitor = {tool}\n\tsshCommand = {tool}\n\tpager = {tool}\n"
                 f"[uploadpack]\n\tpackObjectsHook = {tool}\n"
                 f"[remote \"origin\"]\n\turl = /nonexistent/elsewhere.git\n")
    what = U.review(walled, "main")
    U.push(walled, what)
    assert remote_tip(env, "main") == what.tip
    assert not mark.exists()
    # the control: git run in the walled repository itself does run what was planted
    git(walled, "status")
    assert mark.exists()


def test_git_never_runs_in_the_walled_folder(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    U.setup(env["walled"], str(env["remote"]))
    commit(env["walled"], "a")
    monkeypatch.chdir(env["walled"])
    seen = []
    real = subprocess.run

    def spy(argv, *args, **kwargs):
        seen.append((argv, kwargs.get("cwd")))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(U.subprocess, "run", spy)
    U.push(env["walled"], U.review(env["walled"], "main"))
    assert seen
    for argv, cwd in seen:
        assert cwd == str(U.clone_path(env["walled"]))
        assert argv[1] == f"--git-dir={U.clone_path(env['walled'])}"


@pytest.mark.parametrize("name", ["-x", "a:b", "a..b", "*", "a b", "HEAD", "", "x@{1}", "a\nb"])
def test_odd_branch_names_are_refused(env: dict, name: str) -> None:
    U.setup(env["walled"], str(env["remote"]))
    with pytest.raises(U.PushError, match="not a branch name"):
        U.review(env["walled"], name)


def test_refusals_before_anything_is_fetched(env: dict, tmp_path: Path) -> None:
    with pytest.raises(U.PushError, match="no push clone"):
        U.review(env["walled"], "main")
    with pytest.raises(U.PushError, match="no .git"):
        U.setup(tmp_path, str(env["remote"]))
    with pytest.raises(U.PushError, match="not a usable remote"):
        U.setup(env["walled"], "--upload-pack=evil")
    inside = env["walled"] / "inner.git"
    git(env["walled"], "init", "--quiet", "--bare", str(inside))
    with pytest.raises(U.PushError, match="inside the walled folder"):
        U.setup(env["walled"], str(inside))
    U.setup(env["walled"], str(env["remote"]))
    with pytest.raises(U.PushError, match="could not fetch branch"):
        U.review(env["walled"], "no-such-branch")


def test_push_clone_inside_the_walled_folder_is_refused(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WALLS_HOME", str(env["walled"] / ".walls"))
    with pytest.raises(U.PushError, match="where a box can write"):
        U.setup(env["walled"], str(env["remote"]))


def test_command_line(env: dict) -> None:
    runner = CliRunner()
    folder = ["--folder", str(env["walled"])]
    res = runner.invoke(walls, ["push", *folder])
    assert res.exit_code != 0 and "walls push --setup" in res.output
    res = runner.invoke(walls, ["push", *folder, "--setup", str(env["remote"])])
    assert res.exit_code == 0 and "pushes to" in res.output
    assert "pushes to" in runner.invoke(walls, ["push", *folder]).output
    tip = commit(env["walled"], ".github/workflows/ci.yml")
    res = runner.invoke(walls, ["push", *folder, "main"], input="n\n")
    assert res.exit_code == 0 and "Not pushed." in res.output
    assert "1 commit(s) not on the remote" in res.output and ".github/workflows/ci.yml" in res.output
    assert remote_tip(env, "main") == env["first"]
    res = runner.invoke(walls, ["push", *folder, "main", "deadbeef"], input="y\n")
    assert res.exit_code != 0 and remote_tip(env, "main") == env["first"]
    res = runner.invoke(walls, ["push", *folder, "main", tip[:10]], input="y\n")
    assert res.exit_code == 0 and remote_tip(env, "main") == tip
    res = runner.invoke(walls, ["push", *folder, "main"])
    assert "nothing to push" in res.output
