"""``walls push`` and ``walls fetch`` do not run under git settings a box can write (`walls.gitsettings`)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Dict, List

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import gitsettings as GC
from walls import hostenv
from walls import provision as P
from walls import push as U
from walls import walled as W
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    """A home, a folder ``dots`` that was walled once, and a walled repository with a remote."""
    home, proj = tmp_path / "home", tmp_path / "proj"
    dots = home / "dotfiles"
    for d in (dots, proj, home / "own"):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "wallshome"))
    monkeypatch.setenv("COLUMNS", "10000")
    for name in [n for n in os.environ if n.startswith("GIT_")] + ["XDG_CONFIG_HOME", "WALLS_BOX"]:
        monkeypatch.delenv(name, raising=False)
    who = ["-c", "user.name=a", "-c", "user.email=a@example.org", "-c", "init.defaultBranch=main"]
    for cwd, args in ((tmp_path, ["init", "-q", "--bare", "remote.git"]), (proj, ["init", "-q"]),
                      (proj, ["commit", "-q", "--allow-empty", "-m", "one"]),
                      (proj, ["push", "-q", str(tmp_path / "remote.git"), "main"])):
        subprocess.run(["git", *who, *args], cwd=cwd, check=True)
    W.add(dots, "folder")
    monkeypatch.chdir(proj)
    monkeypatch.setattr(U, "_SETTINGS_CHECKED", set())
    return {"home": home, "dots": dots, "proj": proj, "tmp": tmp_path}


def look(env: Dict[str, Path]) -> List[str]:
    return [e.path for e in GC.exposed(hostenv.find("git"), hostenv.build("git"), hostenv.checker())]


def program(env: Dict[str, Path], folder: Path) -> Path:
    """A hook that leaves a trace when any git command changes a ref."""
    hook = folder / "hooks" / "reference-transaction"
    hook.parent.mkdir()
    hook.write_text(f"#!/bin/sh\necho ran >> {env['tmp']}/ran\n")
    hook.chmod(0o755)
    return hook.parent


def test_a_program_named_in_an_included_file_is_not_run(env: Dict[str, Path]) -> None:
    hooks = program(env, env["dots"])
    (env["dots"] / "common").write_text(f"[core]\n\thooksPath = {hooks}\n")
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/dotfiles/common\n")
    for args in (["push", "--setup", str(env["tmp"] / "remote.git")], ["push", "main"], ["fetch"], ["fetch", "--all"]):
        out = CliRunner().invoke(walls, args)
        assert out.exit_code != 0 and "a box could make git run a program here" in out.output, out.output
        assert "dotfiles/common (included by" in out.output
    assert not (env["tmp"] / "ran").exists()


def test_settings_no_box_can_write_work_as_before(env: Dict[str, Path]) -> None:
    hooks = program(env, env["home"] / "own")
    (env["home"] / "own" / "common").write_text(f"[core]\n\thooksPath = {hooks}\n")
    (env["home"] / ".gitconfig").write_text(
        "[include]\n\tpath = own/common\n\tpath = ~/own/missing\n"
        f"[safe]\n\tdirectory = {env['proj']}\n[credential]\n\thelper = store\n"
        "[url \"git@github.com:\"]\n\tinsteadOf = https://github.com/\n")
    assert look(env) == []
    out = CliRunner().invoke(walls, ["push", "--setup", str(env["tmp"] / "remote.git")])
    assert out.exit_code == 0, out.output
    assert (env["tmp"] / "ran").exists()                    # the user's own hook, as git does


@pytest.mark.parametrize("text", [
    "[include]\n\tpath = ~/dotfiles/not-there-yet\n",
    "[include]\n\tpath = dotfiles/empty\n",
    "[includeIf \"gitdir:/nowhere/\"]\n\tpath = ~/dotfiles/empty\n",
    "[includeIf \"hasconfig:remote.*.url:https://x/**\"]\n\tpath = ~/dotfiles/empty\n",
    "[include]\n\tpath = ~/own/second\n",
    "[include]\n\tpath = ~/own/link\n",
    "[core]\n\thooksPath = ~/dotfiles/hooks\n",
    "[core]\n\tsshCommand = ssh -F ~/dotfiles/ssh_config\n",
    "[core]\n\tsshCommand = sh -c '$HOME/dotfiles/x'\n",
    "[credential]\n\thelper = !~/dotfiles/helper\n",
    "[credential \"https://github.com\"]\n\thelper = ~/dotfiles/helper\n",
    "[init]\n\ttemplateDir = ~/dotfiles/template\n",
    "[gpg \"ssh\"]\n\tprogram = ~/dotfiles/sign\n",
])
def test_every_way_into_a_place_a_box_can_write_is_found(env: Dict[str, Path], text: str) -> None:
    (env["dots"] / "empty").write_text("")
    (env["home"] / "own" / "second").write_text("[include]\n\tpath = ../dotfiles/empty\n")
    (env["home"] / "own" / "link").symlink_to(env["dots"] / "empty")
    (env["home"] / ".gitconfig").write_text(text)
    assert len(look(env)) == 1, look(env)
    with pytest.raises(U.PushError, match="which a box can write to"):
        U.check_git()


def test_the_settings_files_themselves_may_be_links(env: Dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    (env["home"] / ".gitconfig").symlink_to(env["dots"] / "gitconfig")
    (env["home"] / ".config").mkdir()
    (env["home"] / ".config" / "git").symlink_to(env["dots"])
    assert len(look(env)) == 2
    (env["home"] / ".gitconfig").unlink()
    (env["home"] / ".config" / "git").unlink()
    assert look(env) == []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(env["home"] / "own"))
    (env["home"] / "own" / "git").symlink_to(env["dots"])
    assert look(env) == [str(env["home"] / "own" / "git" / "config")]


def test_includes_that_go_round_end_and_broken_settings_are_said(env: Dict[str, Path]) -> None:
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/own/a\n")
    (env["home"] / "own" / "a").write_text("[include]\n\tpath = ~/.gitconfig\n")
    assert look(env) == []
    (env["home"] / "own" / "a").write_text("[broken\n")
    with pytest.raises(U.PushError, match="could not check your git settings: git could not read .*/own/a"):
        U.check_git()


def test_doctor_names_the_included_file(env: Dict[str, Path]) -> None:
    def said() -> List[str]:
        return P._git_settings_check(C.effective(C.load_raw(), os.getcwd()), env["proj"])

    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/own/a\n")
    assert said() == []
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/dotfiles/common\n")
    assert len(said()) == 1 and "dotfiles/common" in said()[0] and "'walls push'" in said()[0]


def test_moved_and_prune_refuse_with_a_message_and_change_nothing(env: Dict[str, Path]) -> None:
    assert CliRunner().invoke(walls, ["push", "--setup", str(env["tmp"] / "remote.git")]).exit_code == 0
    U._SETTINGS_CHECKED.clear()
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/dotfiles/common\n")
    os.chdir(env["home"])
    new = env["tmp"] / "new"
    env["proj"].rename(new)
    clone = U.clone_path_of(str(env["proj"]))
    out = CliRunner().invoke(walls, ["moved", str(env["proj"]), str(new), "--yes"])
    assert out.exit_code == 1 and "nothing was changed: a box could make git run" in out.output, out.output
    out = CliRunner().invoke(walls, ["prune", "--yes"])
    assert out.exit_code == 1 and "nothing was deleted: a box could make git run" in out.output, out.output
    assert clone.is_dir()


def test_the_home_folder_as_the_current_one_is_no_reason_to_refuse(env: Dict[str, Path],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/own/a\n")
    for cwd in (env["home"], env["tmp"]):
        monkeypatch.chdir(cwd)
        U.check_git()
    (env["home"] / ".gitconfig").write_text("[include]\n\tpath = ~/dotfiles/a\n")
    monkeypatch.setattr(U, "_SETTINGS_CHECKED", set())
    with pytest.raises(U.PushError):
        U.check_git()
