"""Tests for ``walls push``: pushing from a walled repository without running git in it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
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
    with pytest.raises(U.OtherRemote, match="nothing changed") as refused:
        U.setup(env["walled"], "git@example.org:other/repo.git")
    assert refused.value.current == str(env["remote"]) and U.remote_url(clone) == str(env["remote"])


def test_the_address_can_be_changed(env: dict) -> None:
    clone = U.setup(env["walled"], str(env["remote"]))
    tip = commit(env["walled"], "a.txt")
    other = env["tmp"] / "other.git"
    git(env["tmp"], "init", "--quiet", "--bare", str(other))
    assert U.setup(env["walled"], str(other), change=True) == clone
    assert U.remote_url(clone) == str(other)
    # nothing of the old remote is taken for the new one's: the whole branch is new there
    what = U.review(env["walled"], "main")
    assert what.remote_tip is None and len(what.commits) == 2 and what.files == ["README", "a.txt"]
    U.push(env["walled"], what)
    assert git(other, "rev-parse", "refs/heads/main") == tip and remote_tip(env, "main") == env["first"]
    assert U.review(env["walled"], "main").up_to_date
    # and back: the old remote is behind again
    U.setup(env["walled"], str(env["remote"]), change=True)
    back = U.review(env["walled"], "main")
    assert back.remote_tip == env["first"] and [c.subject for c in back.commits] == ["add a.txt"]


def test_a_repository_made_in_the_box_gets_its_address_later(env: dict) -> None:
    fresh = env["tmp"] / "fresh"
    git(env["tmp"], "init", "--quiet", str(fresh))
    tip = commit(fresh, "start.py")
    empty = env["tmp"] / "empty.git"
    git(env["tmp"], "init", "--quiet", "--bare", str(empty))
    U.setup(fresh, str(empty))
    what = U.review(fresh, "main")
    assert what.remote_tip is None and what.files == ["start.py"]
    U.push(fresh, what)
    assert git(empty, "rev-parse", "refs/heads/main") == tip


def test_command_line_asks_before_changing_the_address(env: dict) -> None:
    runner = CliRunner()
    here = ["--folder", str(env["walled"])]
    clone = U.setup(env["walled"], str(env["remote"]))
    other = env["tmp"] / "other.git"
    git(env["tmp"], "init", "--quiet", "--bare", str(other))
    no = runner.invoke(walls, ["push", "--setup", str(other), *here], input="n\n")
    assert no.exit_code != 0 and f"This pushes to {env['remote']} now" in no.output and "Not changed." in no.output
    assert U.remote_url(clone) == str(env["remote"])
    yes = runner.invoke(walls, ["push", "--setup", str(other), *here], input="y\n")
    assert yes.exit_code == 0 and f"pushes to: {other}" in yes.output and U.remote_url(clone) == str(other)
    assert runner.invoke(walls, ["push", "--setup", str(env["remote"]), "--yes", *here]).exit_code == 0
    assert U.remote_url(clone) == str(env["remote"])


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
    git(walled, "-c", "fsmonitor.allowRemote=true", "status")            # git 2.56 runs no monitor on NFS without it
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


# --- what is shown is what is pushed (plan A8) -----------------------------------------------

def _dated(repo: Path, name: str, date: str, text: str = "x") -> str:
    """Commit one file with a commit date the box chose."""
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(repo, "add", "-A")
    env = {**os.environ, **ENV, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    subprocess.run(["git", "commit", "--quiet", "-m", f"add {name}"], cwd=repo, env=env, check=True)
    return git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("with_head", [True, False])
def test_a_history_built_to_hide_a_file_shows_it(env: dict, with_head: bool) -> None:
    """Two unrelated lines of history merged; the dates would pick the harmless base."""
    U.setup(env["walled"], str(env["remote"]))
    clone = U.clone_path(env["walled"])
    if not with_head:
        git(clone, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    walled = env["walled"]
    git(walled, "checkout", "--quiet", "--orphan", "side")
    git(walled, "rm", "-rf", "--quiet", ".")
    _dated(walled, ".github/workflows/run.yml", "2001-01-01T00:00:00")
    _dated(walled, "harmless", "2030-01-01T00:00:00")
    git(walled, "checkout", "--quiet", "--orphan", "other")
    git(walled, "rm", "-rf", "--quiet", ".")
    _dated(walled, "second", "1999-01-01T00:00:00")
    git(walled, "merge", "--quiet", "--allow-unrelated-histories", "-m", "join", "side")
    what = U.review(walled, "other")
    assert ".github/workflows/run.yml" in what.files
    assert what.sensitive == [".github/workflows/run.yml"]


def test_a_new_branch_on_top_of_another_remote_branch(env: dict) -> None:
    """The workflow file is already on the remote, in another branch; it runs for the new name too."""
    walled = env["walled"]
    git(walled, "checkout", "--quiet", "-b", "ci")
    commit(walled, ".github/workflows/run.yml")
    git(walled, "push", "--quiet", str(env["remote"]), "ci")
    U.setup(walled, str(env["remote"]))
    git(walled, "checkout", "--quiet", "-b", "feature")
    commit(walled, "plain")
    what = U.review(walled, "feature")
    assert "plain" in what.files
    assert what.sensitive == [".github/workflows/run.yml"]


def test_a_branch_moved_forward_over_another_remote_branch(env: dict) -> None:
    walled = env["walled"]
    git(walled, "checkout", "--quiet", "-b", "ci")
    commit(walled, ".github/workflows/run.yml")
    git(walled, "push", "--quiet", str(env["remote"]), "ci")
    U.setup(walled, str(env["remote"]))
    git(walled, "checkout", "--quiet", "main")
    git(walled, "merge", "--quiet", "--ff-only", "ci")
    what = U.review(walled, "main")
    assert what.commits == []  # every commit is on the remote already, in the other branch
    assert what.files == [".github/workflows/run.yml"] == what.sensitive


def test_a_new_first_commit(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    walled = env["walled"]
    git(walled, "checkout", "--quiet", "--orphan", "fresh")
    git(walled, "rm", "-rf", "--quiet", ".")
    commit(walled, ".envrc")
    commit(walled, "b")
    what = U.review(walled, "fresh")
    assert sorted(what.files) == [".envrc", "b"]
    assert what.sensitive == [".envrc"]


def test_a_file_changed_and_changed_back_in_a_merge_is_listed(env: dict) -> None:
    """A file only a middle commit touches is in no difference of the ends."""
    U.setup(env["walled"], str(env["remote"]))
    walled = env["walled"]
    commit(walled, ".mcp.json", "{}")
    git(walled, "rm", "--quiet", ".mcp.json")
    git(walled, "commit", "--quiet", "-m", "remove it")
    what = U.review(walled, "main")
    assert ".mcp.json" in what.files and what.sensitive == [".mcp.json"]


def test_files_that_git_hooks_come_from_are_flagged() -> None:
    hooks = [".githooks/pre-commit", ".husky/pre-push", "tools/git-hooks/post-merge", "lefthook.yml"]
    assert U.sensitive([*hooks, "src/hooks/useThing.ts"]) == hooks      # 'hooks' alone is a common name for code


def test_sensitive_names_whatever_the_case() -> None:
    assert U.sensitive([".GitHub/workflows/a.yml", "src/x"]) == [".GitHub/workflows/a.yml"]


def test_the_files_are_printed_with_control_characters_made_visible(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(env["walled"])
    U.setup(env["walled"], str(env["remote"]))
    commit(env["walled"], "odd\x1b[2Jname")
    result = CliRunner().invoke(walls, ["push", "main"], input="n\n",
                                env={"WALLS_HOME": str(env["tmp"] / "wallshome")}, catch_exceptions=False)
    assert "odd?[2Jname" in result.output and "\x1b" not in result.output


def test_a_refused_fetch_gives_gits_own_reason(env: dict) -> None:
    U.setup(env["walled"], str(env["remote"]))
    with pytest.raises(U.PushError, match="git said: .*nosuch"):
        U.review(env["walled"], "nosuch")


# --- hardening (plan C11) ----------------------------------------------------------

@pytest.mark.parametrize("text, fixed", [
    ("git version 2.49.0", True), ("git version 2.45.1", True), ("git version 2.45.0", False),
    ("git version 2.44.1", True), ("git version 2.44.0", False), ("git version 2.43.4", True),
    ("git version 2.43.3", False), ("git version 2.39.4", True), ("git version 2.39.3", False),
    ("git version 2.38.9", False), ("git version 2.46", True), ("git version 3.0.0", True),
    ("git version 2.39.5 (Apple Git-154)", True), ("git version 1.8.3.1", False)])
def test_which_git_has_the_fixes(text: str, fixed: bool) -> None:
    assert U.git_is_fixed(U.git_version(text)) is fixed


def test_an_old_git_is_refused(env: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    old = tmp_path / "oldgit" / "git"
    old.parent.mkdir()
    old.write_text("#!/bin/sh\necho git version 2.31.1\n")
    old.chmod(0o755)
    monkeypatch.setattr(U, "_git_program", lambda: str(old))
    with pytest.raises(U.PushError, match="2.31.1.*Put a newer git first"):
        U.check_git()
    old.write_text("#!/bin/sh\necho something else\n")
    with pytest.raises(U.PushError, match="something else"):
        U.check_git()


def test_git_never_fetches_lazily_for_walls() -> None:
    assert U._git_env()["GIT_NO_LAZY_FETCH"] == "1"


def _other_repository(env: dict) -> Path:
    other = env["tmp"] / "other"
    git(env["tmp"], "init", "--quiet", str(other))
    commit(other, "private.txt", "not for the remote")
    return other


def test_a_git_folder_that_is_a_link_or_a_file_is_refused(env: dict) -> None:
    other = _other_repository(env)
    dotgit = env["walled"] / ".git"
    shutil.move(str(dotgit), str(env["tmp"] / "kept.git"))
    dotgit.symlink_to(other / ".git")
    with pytest.raises(U.PushError, match="is a link, not a folder"):
        U.check_folder(env["walled"])
    dotgit.unlink()
    dotgit.write_text(f"gitdir: {other}/.git\n")                    # as a linked worktree or submodule has it
    with pytest.raises(U.PushError, match="is a file"):
        U.setup(env["walled"], str(env["remote"]))


@pytest.mark.parametrize("part", ["objects", "refs", "packed-refs", "objects/pack"])
def test_parts_of_git_that_lead_out_are_refused(env: dict, part: str) -> None:
    other = _other_repository(env)
    here = env["walled"] / ".git" / part
    if here.is_dir():
        shutil.move(str(here), str(env["tmp"] / "kept"))
    elif here.exists():
        here.unlink()
    (other / ".git" / part).touch() if part == "packed-refs" else None
    here.symlink_to(other / ".git" / part)
    with pytest.raises(U.PushError, match="leads out of the walled folder"):
        U.check_folder(env["walled"])


def test_commondir_and_alternates_are_refused(env: dict) -> None:
    other = _other_repository(env)
    git_dir = env["walled"] / ".git"
    alternates = git_dir / "objects" / "info" / "alternates"
    alternates.parent.mkdir(exist_ok=True)
    alternates.write_text(f"{other}/.git/objects\n")
    with pytest.raises(U.PushError, match="names objects outside the walled folder"):
        U.check_folder(env["walled"])
    alternates.write_text("../../../other/.git/objects\n")           # relative, as git allows
    with pytest.raises(U.PushError, match="names objects outside"):
        U.check_folder(env["walled"])
    inside = env["walled"] / "sub" / "objects"
    inside.mkdir(parents=True)
    alternates.write_text(f"{inside}\n")                             # inside the walled folder: fine
    U.check_folder(env["walled"])
    alternates.unlink()
    (git_dir / "commondir").write_text(f"{other}/.git\n")
    with pytest.raises(U.PushError, match="commondir"):
        U.check_folder(env["walled"])


def test_links_deeper_in_a_git_folder_are_refused(env: dict) -> None:
    """A branch and the folders of single objects as links: a box knows their names without seeing the other repository."""
    other = _other_repository(env)
    git_dir = env["walled"] / ".git"
    branch = git_dir / "refs" / "heads" / "stolen"
    branch.symlink_to(other / ".git" / "refs" / "heads" / "main")
    with pytest.raises(U.PushError, match="stolen is a link"):
        U.check_folder(env["walled"])
    branch.unlink()
    U.check_folder(env["walled"])
    name = next(f"{i:02x}" for i in range(256) if not (git_dir / "objects" / f"{i:02x}").exists())
    (git_dir / "objects" / name).symlink_to(other / ".git" / "objects" / name)
    with pytest.raises(U.PushError, match="is a link"):
        U.check_folder(env["walled"])
    (git_dir / "objects" / name).unlink()
    (git_dir / "reftable").symlink_to(other / ".git" / "refs")
    with pytest.raises(U.PushError, match="leads out of the walled folder"):
        U.check_folder(env["walled"])


def test_alternates_that_lead_out_by_way_of_another_are_refused(env: dict) -> None:
    other = _other_repository(env)
    private = git(other, "rev-parse", "HEAD")
    U.setup(env["walled"], str(env["remote"]))
    git_dir = env["walled"] / ".git"
    middle = env["walled"] / "middle"
    (middle / "info").mkdir(parents=True)
    (git_dir / "objects" / "info").mkdir(exist_ok=True)
    alternates = git_dir / "objects" / "info" / "alternates"
    alternates.write_text(f"{middle}\n")
    (middle / "info" / "alternates").write_text(f"{other}/.git/objects\n")
    (git_dir / "refs" / "heads" / "stolen").write_text(private + "\n")
    with pytest.raises(U.PushError, match="names objects outside the walled folder"):
        U.review(env["walled"], "stolen")
    (middle / "info" / "alternates").write_text(f"{git_dir}/objects\n")       # in a circle, and all inside: fine
    U.check_folder(env["walled"])
    # far down in a long file, and a line that is another path to git than to a reader that splits at \v
    (middle / "info" / "alternates").write_text(f"{middle}\n" * 60000 + f"{other}/.git/objects\n")
    with pytest.raises(U.PushError, match="names objects outside"):
        U.check_folder(env["walled"])
    (middle / "info" / "alternates").unlink()
    odd = env["walled"] / "x\vy"
    odd.mkdir()
    alternates.write_text(f"{odd}/../../other/.git/objects\n")
    with pytest.raises(U.PushError, match="names objects outside"):
        U.check_folder(env["walled"])
    alternates.write_text(f"{middle}\0x\n")
    with pytest.raises(U.PushError, match="names objects outside"):
        U.check_folder(env["walled"])


@pytest.mark.parametrize("line, fine", [
    ("refStorage = files", True), ("refstorage=reftable", True), ('refStorage = "files"  ; a note', True),
    ("refStorage = reftable://{other}/.git", False), ('REFSTORAGE="files://{other}/.git"', False),
    ("refStorage = files\\\n://{other}/.git", False), ('refStorage = reftable""://{other}/.git', False)])
def test_a_ref_storage_with_an_address_is_refused(env: dict, line: str, fine: bool) -> None:
    """A git of 2026 takes an address here: the branches of any repository then count as this one's."""
    config = env["walled"] / ".git" / "config"
    config.write_text(config.read_text() + "[extensions]\n\t" + line.replace("{other}", str(env["tmp"] / "other")) + "\n")
    if fine:
        U.check_folder(env["walled"])
    else:
        with pytest.raises(U.PushError, match="refStorage that is not just"):
            U.check_folder(env["walled"])


def test_the_commits_of_another_repository_cannot_be_offered_through_alternates(env: dict) -> None:
    """What the check is for: without it the fetch would bring the other repository's commits."""
    other = _other_repository(env)
    U.setup(env["walled"], str(env["remote"]))
    git_dir = env["walled"] / ".git"
    (git_dir / "objects" / "info").mkdir(exist_ok=True)
    (git_dir / "objects" / "info" / "alternates").write_text(f"{other}/.git/objects\n")
    tip = git(other, "rev-parse", "HEAD").strip()
    (git_dir / "refs" / "heads" / "leak").write_text(tip + "\n")
    with pytest.raises(U.PushError, match="names objects outside"):
        U.review(env["walled"], "leak")


def test_what_runs_commands_in_the_walled_repository(env: dict) -> None:
    git_dir = env["walled"] / ".git"
    assert U.runs_commands(str(env["walled"])) == []                   # sample hooks do not count
    (git_dir / "hooks").mkdir(exist_ok=True)
    (git_dir / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    with open(git_dir / "config", "a") as fh:
        fh.write('[core]\n\thooksPath = /x\n\tsshCommand = evil\n[include]\n\tpath = /y\n'
                 '[filter "lfs"]\n\tclean = git-lfs clean\n[user]\n\tname = n\n')
    found = U.runs_commands(str(env["walled"]))
    assert found[0] == "hooks: pre-commit"
    for key in ("core.hookspath", "core.sshcommand", "include", "filter.clean"):
        assert key in found[1]
    assert "user.name" not in found[1]


# --------------------------------------------------------------------------
# submodules
# --------------------------------------------------------------------------

@pytest.fixture
def sub(env: dict) -> dict:
    """The walled repository with a submodule ``lib`` that has a remote of its own, both pushed."""
    tmp = env["tmp"]
    lib_remote = tmp / "lib.git"
    git(tmp, "init", "--quiet", "--bare", str(lib_remote))
    seed = tmp / "seed"
    git(tmp, "init", "--quiet", str(seed))
    lib_first = commit(seed, "lib.py", "one")
    git(seed, "push", "--quiet", str(lib_remote), "main")
    git(lib_remote, "symbolic-ref", "HEAD", "refs/heads/main")
    git(env["walled"], "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(lib_remote), "lib")
    git(env["walled"], "commit", "--quiet", "-m", "a submodule")
    git(env["walled"], "push", "--quiet", str(env["remote"]), "main")
    U.setup(env["walled"], str(env["remote"]))
    return {**env, "lib_remote": lib_remote, "lib": env["walled"] / "lib", "lib_first": lib_first}


def work_in_submodule(sub: dict, name: str = "more.py") -> tuple:
    """Commit in the submodule and record it in the repository; return both commits."""
    inner = commit(sub["lib"], name)
    git(sub["walled"], "add", "lib")
    git(sub["walled"], "commit", "--quiet", "-m", "move lib on")
    return inner, git(sub["walled"], "rev-parse", "HEAD")


def lib_tip(sub: dict, branch: str = "main") -> str:
    return git(sub["lib_remote"], "rev-parse", f"refs/heads/{branch}")


def test_a_submodules_commits_are_pushed_before_the_branch(sub: dict) -> None:
    assert (sub["lib"] / ".git").is_file()   # as git makes it: the commits are under .git/modules
    clone = U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    assert clone == U.submodule_clone_path(sub["walled"], "lib") and clone != U.clone_path(sub["walled"])
    assert U.submodules(sub["walled"]) == [{"path": "lib", "clone": str(clone), "url": str(sub["lib_remote"]),
                                           "branch": ""}]
    inner, outer = work_in_submodule(sub)
    what = U.review(sub["walled"], "main")
    assert what.tip == outer and what.files == ["lib"] and what.left_out == []
    (part,) = what.submodules
    assert (part.path, part.tip, part.branch, part.remote_tip) == ("lib", inner, "main", sub["lib_first"])
    assert part.files == ["more.py"] and [c.subject for c in part.commits] == ["add more.py"]
    assert lib_tip(sub) == sub["lib_first"]          # nothing is pushed by looking
    U.push(sub["walled"], what)
    assert lib_tip(sub) == inner and remote_tip(sub, "main") == outer
    again = U.review(sub["walled"], "main")
    assert again.nothing_to_push and again.submodules == []


def test_a_submodule_without_a_push_clone_is_named_and_left(sub: dict) -> None:
    inner, outer = work_in_submodule(sub)
    what = U.review(sub["walled"], "main")
    assert what.submodules == [] and what.left_out == [("lib", inner)]
    U.push(sub["walled"], what)
    assert remote_tip(sub, "main") == outer and lib_tip(sub) == sub["lib_first"]
    # set up afterwards: the branch is up to date, the submodule's commit is still pushed
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    later = U.review(sub["walled"], "main")
    assert later.up_to_date and not later.nothing_to_push and later.left_out == []
    U.push(sub["walled"], later)
    assert lib_tip(sub) == inner


def test_a_submodule_that_the_branch_does_not_move_is_not_named(sub: dict) -> None:
    commit(sub["walled"], "other.txt")
    what = U.review(sub["walled"], "main")
    assert what.left_out == [] and what.submodules == []


def test_the_address_in_gitmodules_is_not_used(sub: dict) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    other = sub["tmp"] / "other.git"
    git(sub["tmp"], "init", "--quiet", "--bare", str(other))
    # a box points everything it can write at another repository
    (sub["walled"] / ".gitmodules").write_text(f'[submodule "lib"]\n\tpath = lib\n\turl = {other}\n')
    git(sub["walled"], "config", "submodule.lib.url", str(other))
    git(sub["lib"], "config", "remote.origin.url", str(other))
    git(sub["lib"], "config", "remote.origin.pushurl", str(other))
    git(sub["walled"], "add", ".gitmodules")
    inner, _ = work_in_submodule(sub)
    what = U.review(sub["walled"], "main")
    assert what.submodules[0].url == str(sub["lib_remote"]) and ".gitmodules" in what.sensitive
    U.push(sub["walled"], what)
    assert lib_tip(sub) == inner
    assert git(other, "for-each-ref") == ""


def test_hooks_of_a_submodule_do_not_run(sub: dict) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    git_dir = Path(git(sub["lib"], "rev-parse", "--absolute-git-dir"))
    marker = sub["tmp"] / "ran"
    inner, _ = work_in_submodule(sub)
    # planted after the commits: the git of this test, standing in for the box, would run them too
    with open(git_dir / "config", "a") as fh:
        fh.write(f"[core]\n\tsshCommand = touch {marker}\n\tfsmonitor = touch {marker}\n"
                 f"[uploadpack]\n\tpackObjectsHook = touch {marker}\n")
    for name in ("pre-push", "post-upload-pack", "pre-auto-gc", "reference-transaction"):
        hook = git_dir / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
    assert not marker.exists()
    what = U.review(sub["walled"], "main")
    U.push(sub["walled"], what)
    assert lib_tip(sub) == inner and not marker.exists()


def test_a_submodule_commit_that_does_not_build_on_the_remote_is_refused(sub: dict) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    elsewhere = sub["tmp"] / "elsewhere"
    git(sub["tmp"], "clone", "--quiet", str(sub["lib_remote"]), str(elsewhere))
    commit(elsewhere, "theirs.py")
    git(elsewhere, "push", "--quiet", "origin", "main")
    theirs = lib_tip(sub)
    work_in_submodule(sub)
    with pytest.raises(U.PushError, match="submodule lib: main on its remote .* does not build on"):
        U.review(sub["walled"], "main")
    assert lib_tip(sub) == theirs and remote_tip(sub, "main") != git(sub["walled"], "rev-parse", "HEAD")


def test_a_submodule_can_be_pushed_to_a_branch_of_choice(sub: dict) -> None:
    clone = U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]), "work")
    assert U.submodule_branch(clone) == "work"
    inner, _ = work_in_submodule(sub)
    what = U.review(sub["walled"], "main")
    assert what.submodules[0].branch == "work" and what.submodules[0].remote_tip is None
    U.push(sub["walled"], what)
    assert lib_tip(sub, "work") == inner and lib_tip(sub) == sub["lib_first"]
    with pytest.raises(U.PushError, match="not a branch name"):
        U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]), "--force")


def test_a_commit_the_submodules_remote_has_is_not_read_from_the_folder(sub: dict,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    inner = commit(sub["lib"], "more.py")
    git(sub["lib"], "push", "--quiet", str(sub["lib_remote"]), "HEAD:refs/heads/main")
    git(sub["walled"], "add", "lib")
    git(sub["walled"], "commit", "--quiet", "-m", "move lib on")
    monkeypatch.setattr(U, "fetch_submodule", lambda *a: pytest.fail("read from the walled folder"))
    what = U.review(sub["walled"], "main")
    assert what.submodules == [] and what.left_out == [] and not what.up_to_date
    assert lib_tip(sub) == inner


def test_a_submodule_with_a_git_folder_of_its_own(sub: dict) -> None:
    git(sub["walled"], "submodule", "--quiet", "deinit", "-f", "lib")
    shutil.rmtree(sub["walled"] / ".git" / "modules" / "lib")
    shutil.rmtree(sub["lib"])
    git(sub["walled"], "clone", "--quiet", str(sub["lib_remote"]), "lib")
    assert (sub["lib"] / ".git").is_dir()
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    inner, outer = work_in_submodule(sub)
    U.push(sub["walled"], U.review(sub["walled"], "main"))
    assert lib_tip(sub) == inner and remote_tip(sub, "main") == outer


def test_a_submodule_whose_commits_lie_outside_the_folder_is_refused(sub: dict) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    private = sub["tmp"] / "private"
    git(sub["tmp"], "init", "--quiet", str(private))
    secret = commit(private, "secret.txt", "not for the remote")
    work_in_submodule(sub)
    dot = sub["lib"] / ".git"
    kept = dot.read_text()
    # the box records the other repository's commit and points the submodule at it
    git(sub["walled"], "update-index", "--cacheinfo", f"160000,{secret},lib")
    git(sub["walled"], "commit", "--quiet", "-m", "point lib elsewhere")
    dot.write_text(f"gitdir: {private / '.git'}\n")
    with pytest.raises(U.PushError, match="outside the walled folder"):
        U.review(sub["walled"], "main")
    dot.unlink()
    dot.symlink_to(private / ".git")
    with pytest.raises(U.PushError, match="is a link"):
        U.review(sub["walled"], "main")
    dot.unlink()
    dot.write_text(kept)
    modules = sub["walled"] / ".git" / "modules" / "lib"
    shutil.rmtree(modules / "objects")
    (modules / "objects").symlink_to(private / ".git" / "objects")
    with pytest.raises(U.PushError, match="leads out of the walled folder"):
        U.review(sub["walled"], "main")
    assert lib_tip(sub) == sub["lib_first"] and remote_tip(sub, "main") == git(sub["walled"], "rev-parse", "HEAD~2")


def test_a_recorded_commit_the_submodule_does_not_have_stops_the_push(sub: dict) -> None:
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    git(sub["walled"], "update-index", "--cacheinfo", f"160000,{'1' * 40},lib")
    git(sub["walled"], "commit", "--quiet", "-m", "a commit nobody has")
    with pytest.raises(U.PushError, match="did not arrive"):
        U.review(sub["walled"], "main")


@pytest.mark.parametrize("path", ["", "/abs", "../up", "a/../../b", ".git", "lib/.git", "a\x1bb"])
def test_odd_submodule_paths_are_refused(sub: dict, path: str) -> None:
    with pytest.raises(U.PushError, match="not the path of a submodule"):
        U.setup_submodule(sub["walled"], path, str(sub["lib_remote"]))


def test_setting_up_a_submodule_asks_for_what_is_there(sub: dict, env: dict) -> None:
    with pytest.raises(U.PushError, match="not checked out"):
        U.setup_submodule(sub["walled"], "nothing", str(sub["lib_remote"]))
    with pytest.raises(U.PushError, match="inside the walled folder"):
        U.setup_submodule(sub["walled"], "lib", str(sub["walled"] / ".git" / "modules" / "lib"))
    U.setup_submodule(sub["walled"], "lib", str(sub["lib_remote"]))
    assert U.setup_submodule(sub["walled"], "lib/", str(sub["lib_remote"])) == U.submodule_clone_path(sub["walled"], "lib")
    with pytest.raises(U.OtherRemote):
        U.setup_submodule(sub["walled"], "lib", "git@example.org:other/lib.git")
    moved = sub["tmp"] / "moved.git"
    git(sub["tmp"], "init", "--quiet", "--bare", str(moved))
    clone = U.setup_submodule(sub["walled"], "lib", str(moved), "main", change=True)
    assert U.remote_url(clone) == str(moved)
    inner, _ = work_in_submodule(sub)
    what = U.review(sub["walled"], "main")
    assert what.submodules[0].url == str(moved) and what.submodules[0].remote_tip is None
    U.push(sub["walled"], what)
    assert git(moved, "rev-parse", "refs/heads/main") == inner and lib_tip(sub) == sub["lib_first"]
    assert len(U.submodules(sub["walled"])) == 1


def test_a_submodule_needs_the_repository_set_up_first(env: dict) -> None:
    git(env["walled"], "init", "--quiet", "lib")
    with pytest.raises(U.PushError, match="for the repository itself first"):
        U.setup_submodule(env["walled"], "lib", str(env["remote"]))


def test_inside_a_submodule_the_refusal_names_the_way(sub: dict) -> None:
    with pytest.raises(U.PushError, match="--setup URL --submodule PATH"):
        U.setup(sub["lib"], str(sub["lib_remote"]))


def test_command_line_with_a_submodule(sub: dict) -> None:
    runner = CliRunner()
    here = ["--folder", str(sub["walled"])]
    made = runner.invoke(walls, ["push", "--setup", str(sub["lib_remote"]), "--submodule", "lib", *here])
    assert made.exit_code == 0 and "Push clone of submodule lib" in made.output and "branch main" in made.output
    shown = runner.invoke(walls, ["push", *here])
    assert shown.exit_code == 0 and "Submodule lib:" in shown.output
    for wrong in (["push", "--submodule", "lib", *here], ["push", "--setup", "x", "--submodule-branch", "b", *here]):
        assert runner.invoke(walls, wrong).exit_code != 0
    inner, outer = work_in_submodule(sub)
    asked = runner.invoke(walls, ["push", "main", *here], input="n\n")
    assert asked.exit_code == 0 and "Not pushed." in asked.output
    assert f"Submodule lib at {inner[:12]}" in asked.output and "Push main and 1 submodule(s)?" in asked.output
    assert "  1 commit(s) not on the remote:" in asked.output and "    more.py" in asked.output
    assert lib_tip(sub) == sub["lib_first"] and remote_tip(sub, "main") != outer
    done = runner.invoke(walls, ["push", "main", "--yes", *here])
    assert done.exit_code == 0 and lib_tip(sub) == inner and remote_tip(sub, "main") == outer
    assert "nothing to push" in runner.invoke(walls, ["push", "main", *here]).output


def test_command_line_names_a_submodule_it_leaves(sub: dict) -> None:
    inner, _ = work_in_submodule(sub)
    out = CliRunner().invoke(walls, ["push", "main", "--folder", str(sub["walled"])], input="n\n").output
    assert f"Submodule lib is moved to {inner[:12]}" in out and "walls push --setup URL --submodule lib" in out
    assert "Push main?" in out


def test_setup_for_a_repository_that_is_not_there_says_how_to_make_it(env: dict) -> None:
    missing = env["tmp"] / "not-made-yet.git"
    with pytest.raises(U.PushError) as failed:
        U.setup(env["walled"], str(missing))
    said = str(failed.value)
    assert f"could not fetch from {missing}; git said: " in said
    assert "If the repository does not exist yet, create it on the host first, empty, and run this again." in said
    assert "gh repo create" not in said                               # no GitHub address: no command of GitHub's
    git(env["tmp"], "init", "--quiet", "--bare", str(missing))         # made, empty: the same command goes through
    assert U.setup(env["walled"], str(missing)) == U.clone_path(env["walled"])


def test_the_hint_for_github_names_the_command_and_only_when_the_repository_is_not_there() -> None:
    gone = "ERROR: Repository not found. fatal: Could not read from remote repository."
    for url in ("git@github.com:my-org/my-project.git", "https://github.com/my-org/my-project",
                "ssh://git@github.com/my-org/my-project.git", "https://github.com/my-org/my-project.git/"):
        hint = U.not_there_hint(url, gone)
        assert "    gh repo create my-org/my-project --private      (or --public)\n" in hint, url
        assert "Leave out --add-readme, --license and --gitignore." in hint and "outside the box" in hint
        assert "no access" in hint                                    # GitHub says the same for a repository you may not see
    assert "gh repo create" in U.not_there_hint("git@github.com:me/x.git", "remote: Repository not found.")
    assert U.not_there_hint("git@github.com:me/x.git", "ssh: connect to host github.com port 22: timed out") == ""
    assert U.not_there_hint("git@github.com:me/x.git", "Permission denied (publickey).") == ""
    assert "gh repo create" not in U.not_there_hint("git@gitlab.com:me/x.git", gone)


def test_fetch_hands_the_remote_s_commits_to_the_folder_as_a_file(env: dict) -> None:
    walled, remote, tmp = env["walled"], env["remote"], env["tmp"]
    with pytest.raises(U.PushError, match="no push clone for this folder yet"):
        U.fetch(walled)
    U.setup(walled, str(remote))
    nothing = U.fetch(walled)                                          # the default branch; the folder has all of it
    assert nothing.branch == "main" and nothing.path is None and not (walled / U.BUNDLE).exists()
    other = tmp / "other"                                             # somebody else pushes two commits
    git(tmp, "clone", "--quiet", str(remote), str(other))
    commit(other, "theirs", "1")
    tip = commit(other, "theirs2", "2")
    git(other, "push", "--quiet", "origin", "main")
    mine = commit(walled, "mine", "3")                                # and the box went on meanwhile
    (walled / U.BUNDLE).symlink_to(tmp / "outside")                   # a link a box made is not written through
    (walled / ".git" / "hooks" / "post-merge").write_text("#!/bin/sh\ntouch " + str(tmp / "hook-ran") + "\n")
    (walled / ".git" / "hooks" / "post-merge").chmod(0o755)
    got = U.fetch(walled, "main")
    assert got.remote_tip == tip and got.have == mine and got.commits == 2
    assert got.path == walled / U.BUNDLE and not got.path.is_symlink() and not (tmp / "outside").exists()
    assert not (tmp / "hook-ran").exists()                            # git was not run in the folder
    assert not list((env["tmp"] / "wallshome" / "push").glob("*.bundle"))      # no file left beside the clones
    # in the box: the file holds only what the folder lacks, and fetching from it brings the branch
    assert got.path.stat().st_size < 2000
    git(walled, "fetch", "--quiet", U.BUNDLE, "+refs/remotes/origin/main:refs/remotes/origin/main")
    git(walled, "merge", "--quiet", "-m", "merge", "origin/main")
    assert (walled / "theirs2").read_text() == "2" and (walled / "mine").is_file()
    with pytest.raises(U.PushError, match="has no branch nosuch"):
        U.fetch(walled, "nosuch")


def test_fetch_of_a_branch_the_folder_does_not_have_is_its_whole_history(env: dict) -> None:
    walled, remote, tmp = env["walled"], env["remote"], env["tmp"]
    other = tmp / "other"
    git(tmp, "clone", "--quiet", str(remote), str(other))
    git(other, "checkout", "--quiet", "-b", "feature")
    tip = commit(other, "new", "n")
    git(other, "push", "--quiet", "origin", "feature")
    U.setup(walled, str(remote))
    got = U.fetch(walled, "feature")
    assert got.have is None and got.commits == 2 and got.remote_tip == tip
    out = CliRunner().invoke(walls, ["fetch", "feature", "--folder", str(walled)])
    assert out.exit_code == 0, out.output
    assert f"Written: {walled / U.BUNDLE}" in out.output and "so all of its history" in out.output
    assert ("    git fetch walls-fetch.bundle +refs/remotes/origin/feature:refs/remotes/origin/feature && "
            "git checkout -b feature origin/feature && rm walls-fetch.bundle") in out.output
    git(walled, "fetch", "--quiet", U.BUNDLE, "+refs/remotes/origin/feature:refs/remotes/origin/feature")
    assert git(walled, "rev-parse", "origin/feature") == tip
    assert CliRunner().invoke(walls, ["pull", "--folder", str(walled)]).exit_code == 2    # the name before 0.4.22


def test_fetch_all_hands_every_branch_the_folder_lacks(env: dict) -> None:
    walled, remote, tmp = env["walled"], env["remote"], env["tmp"]
    U.setup(walled, str(remote))
    out = CliRunner().invoke(walls, ["fetch", "--all", "--folder", str(walled)])
    assert out.exit_code == 0 and "The folder has all the branches of" in out.output and "Nothing was written" in out.output
    assert not (walled / U.BUNDLE).exists()
    other = tmp / "other"
    git(tmp, "clone", "--quiet", str(remote), str(other))
    on_main = commit(other, "theirs", "1")
    git(other, "checkout", "--quiet", "-b", "feature")
    on_feature = commit(other, "new", "n")
    git(other, "checkout", "--quiet", "-b", "same", env["first"])        # a branch at a commit the folder has
    git(other, "push", "--quiet", "origin", "main", "feature", "same")
    commit(walled, "mine", "3")
    got = U.fetch_all(walled)
    assert got.branches == ["feature", "main"] and got.commits == 2 and got.path == walled / U.BUNDLE
    out = CliRunner().invoke(walls, ["fetch", "--all", "--folder", str(walled)])
    assert out.exit_code == 0, out.output
    assert "2 branch(es) of" in out.output and "2 commit(s) the folder does not have: feature, main" in out.output
    assert "    git fetch walls-fetch.bundle '+refs/remotes/origin/*:refs/remotes/origin/*' && rm walls-fetch.bundle" in out.output
    git(walled, "fetch", "--quiet", U.BUNDLE, "+refs/remotes/origin/*:refs/remotes/origin/*")
    assert git(walled, "rev-parse", "origin/main") == on_main and git(walled, "rev-parse", "origin/feature") == on_feature
    assert "origin/HEAD" not in git(walled, "branch", "-r")
    assert U.fetch_all(walled).path is None                           # brought in as origin/NAME: not handed again
    # a branch that is gone from the folder is not counted as had: the next file can still be fetched from
    git(walled, "checkout", "--quiet", "-b", "tmp-branch")
    commit(walled, "gone", "g")
    U.fetch_all(walled)
    git(walled, "checkout", "--quiet", "main")
    git(walled, "branch", "--quiet", "-D", "tmp-branch")
    git(other, "checkout", "--quiet", "main")
    commit(other, "more", "m")
    git(other, "push", "--quiet", "origin", "main")
    assert U.fetch_all(walled).branches == ["main"]
    git(walled, "bundle", "verify", "--quiet", U.BUNDLE)
    out = CliRunner().invoke(walls, ["fetch", "--all", "main", "--folder", str(walled)])
    assert out.exit_code != 0 and "--all is every branch" in out.output


def test_a_trace_file_in_the_users_git_settings_is_not_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git writes the files that ``trace2`` names in the global settings, for any command."""
    targets = [tmp_path / t for t in ("normal", "event", "perf")]
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    (home / ".gitconfig").write_text(f"[include]\n\tpath = {tmp_path / 'inc'}\n")
    (tmp_path / "inc").write_text("[trace2]\n" + "".join(f"\t{t.name}Target = {t}\n" for t in targets))
    plain = {k: v for k, v in U._git_env().items() if not k.startswith("GIT_TRACE2")}
    subprocess.run(["git", "config", "--get", "user.name"], env=plain, capture_output=True, cwd="/")
    assert all(t.exists() for t in targets)             # what is prevented
    for t in targets:
        t.unlink()
    clone = tmp_path / "clone"
    subprocess.run([U._git_program(), "init", "--quiet", "--bare", str(clone)], env=U._git_env(), check=True, cwd="/")
    U._git(clone, "config", "--get", "user.name", check=False)
    assert not any(t.exists() for t in targets)


# --- tags ---------------------------------------------------------------------------

def remote_tags(env: dict) -> dict:
    """The tags of the remote and what each names."""
    lines = git(env["remote"], "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/tags").splitlines()
    return dict(line.split() for line in lines)


def push_cli(env: dict, *args: str, input: str = "y\n"):
    return CliRunner().invoke(walls, ["push", *args, "--folder", str(env["walled"])], input=input)


def test_a_tag_is_shown_and_pushed_as_it_is(env: dict) -> None:
    walled = env["walled"]
    U.setup(walled, str(env["remote"]))
    git(walled, "tag", "light")
    git(walled, "tag", "-a", "v1.0", "-m", "First\n\nwith \x1b[31mcolour")
    git(walled, "tag", "other")
    no = push_cli(env, "--tag", "v1.0", input="n\n")
    assert "Not pushed." in no.output and remote_tags(env) == {}
    yes = push_cli(env, "--tag", "v1.0", "--tag", "light")
    assert yes.exit_code == 0 and "Push tag v1.0 and tag light?" in yes.output, yes.output
    assert "with the message:\n    First\n\n    with ?[31mcolour\n" in yes.output and "add README" in yes.output
    assert "can start" not in yes.output                                   # there is no workflow
    # the tag object itself, with its message; and no tag that was not named
    assert remote_tags(env) == {"v1.0": git(walled, "rev-parse", "refs/tags/v1.0"), "light": env["first"]}
    again = push_cli(env, "--tag", "v1.0", input="")
    assert again.exit_code == 0 and "already on" in again.output and "?" not in again.output


def test_a_branch_and_a_tag_on_it_go_together(env: dict) -> None:
    walled = env["walled"]
    U.setup(walled, str(env["remote"]))
    tip = commit(walled, ".github/workflows/release.yml")
    git(walled, "tag", "v2")
    alone = push_cli(env, "--tag", "v2")
    assert alone.exit_code != 0 and "no branch on the remote has" in alone.output and remote_tags(env) == {}
    both = push_cli(env, "main", tip[:8], "--tag", "v2")
    assert both.exit_code == 0 and "Push main and tag v2?" in both.output, both.output
    assert "A new tag can start" in both.output
    assert remote_tip(env, "main") == tip and remote_tags(env) == {"v2": tip}
    # the branch is there already: only the tag is asked about
    git(walled, "tag", "v3")
    late = push_cli(env, "main", "--tag", "v3")
    assert late.exit_code == 0 and "nothing to push" in late.output and "Push tag v3?" in late.output
    assert set(remote_tags(env)) == {"v2", "v3"}
    # a tag beside the branch would bring a commit nobody was shown
    git(walled, "checkout", "--quiet", "-b", "side")
    commit(walled, "hidden")
    git(walled, "tag", "v4")
    git(walled, "checkout", "--quiet", "main")
    commit(walled, "seen")
    beside = push_cli(env, "main", "--tag", "v4")
    assert beside.exit_code != 0 and "nor main" in beside.output and remote_tip(env, "main") == tip


def test_a_tag_of_the_remote_is_not_moved(env: dict) -> None:
    walled = env["walled"]
    U.setup(walled, str(env["remote"]))
    git(walled, "tag", "v1")
    shown = U.review_tag(walled, "v1")
    git(env["remote"], "tag", "-a", "v1", "-m", "somebody else's", "main")          # between the question and the push
    there = remote_tags(env)
    with pytest.raises(U.PushError, match="failed"):
        U.push_tag(walled, shown)
    assert push_cli(env, "--tag", "v1").exit_code != 0 and remote_tags(env) == there
    with pytest.raises(U.PushError, match="another tag v1 already"):
        U.review_tag(walled, "v1")


def test_what_is_pushed_is_the_tag_that_was_shown(env: dict) -> None:
    walled = env["walled"]
    U.setup(walled, str(env["remote"]))
    git(walled, "tag", "-a", "v1", "-m", "one")
    shown = U.review_tag(walled, "v1")
    was = git(walled, "rev-parse", "refs/tags/v1")
    git(walled, "tag", "-f", "-a", "v1", "-m", "two")
    U.push_tag(walled, shown)
    assert shown.message == ["one"] and remote_tags(env) == {"v1": was}


def test_tags_that_do_not_name_a_commit_or_are_no_names(env: dict) -> None:
    walled = env["walled"]
    U.setup(walled, str(env["remote"]))
    git(walled, "tag", "tree", "HEAD^{tree}")
    git(walled, "tag", "-a", "inner", "-m", "x")
    git(walled, "tag", "-a", "nested", "-m", "x", "inner")
    for name, why in (("tree", "does not name a commit"), ("nested", "does not name a commit"), ("gone", "could not fetch tag"),
                      ("--all", "not a tag name"), ("a:b", "not a tag name"), ("", "not a tag name")):
        with pytest.raises(U.PushError, match=why):
            U.review_tag(walled, name)
    git(walled, "update-ref", "refs/tags/v9", "refs/tags/inner")                    # a tag object under another name
    with pytest.raises(U.PushError, match="calls itself 'inner'"):
        U.review_tag(walled, "v9")
