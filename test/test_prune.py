"""``walls prune``: what walls keeps for folders that are gone, or went unused, found and deleted."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import cli
from walls import config as C
from walls import prune as R
from walls import push as P
from walls import walled as W
from walls.cli import walls

GIT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.org", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(walls, list(args), input=input)


def walled(folder: Path) -> dict:
    """Make *folder* a walled folder with settings, a box home, a scratch folder and a push clone."""
    folder.mkdir(parents=True)
    key = C.folder_key(folder)
    assert run("config", "set", "slurm.max_jobs", "7", "--folder", str(folder)).exit_code == 0
    W.add(key, "folder", again=True)
    home = C.own_home_path(key)
    (home / ".claude").mkdir(parents=True)
    (home / ".claude.json").write_text("x" * 5000)
    work = C.expand(C.effective(C.load_raw())["paths"]["work"]) / W.scratch_name(key)
    work.mkdir(parents=True)
    (work / "data").write_text("y" * 3000)
    clone = P.clone_path_of(key)
    clone.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--quiet", "--bare", str(clone)], check=True)
    P.set_source(clone, key)
    return {"folder": folder, "key": key, "home": home, "work": work, "clone": clone}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A home of the test's own with two walled folders: one that will go, one that stays."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    for name, value in GIT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    return {"tmp": tmp_path, "old": walled(tmp_path / "shared" / "old"), "kept": walled(tmp_path / "shared" / "kept")}


def test_nothing_is_offered_while_the_folders_are_there(env: dict) -> None:
    out = run("prune")
    assert out.exit_code == 0 and "Nothing to delete: every folder walls keeps something for is still there" in out.output
    assert "--older-than AGE also offers folders that went unused" in out.output
    out = run("prune", str(env["old"]["folder"]))
    assert out.exit_code != 0 and "is still there. 'walls home remove' deletes its box home" in out.output
    assert run("prune", "/no/such/place").exit_code != 0


def test_what_is_kept_for_a_folder_that_is_gone_is_listed_asked_for_and_deleted(env: dict) -> None:
    old, kept = env["old"], env["kept"]
    shutil.rmtree(old["folder"])
    out = run("prune", "--dry-run")
    assert out.exit_code == 0, out.output
    assert f"\n{old['key']}    gone; last used " in out.output and kept["key"] not in out.output
    for what in ("box home (Claude Code, its login and its conversations there)", "scratch folder", "push clone",
                 "settings and permissions in the configuration file", "entry on the record of walled folders"):
        assert what in out.output, what
    assert "could be freed. Nothing was deleted (--dry-run)." in out.output and "walls moved OLD NEW" in out.output
    assert old["home"].is_dir()
    out = run("prune", input="\n")                                     # Enter: no
    assert "  Kept." in out.output and old["home"].is_dir() and old["key"] in C.load_raw()["folders"]
    out = run("prune", input="y\n")
    assert out.exit_code == 0, out.output
    assert not old["home"].exists() and not old["work"].exists() and not old["clone"].exists()
    raw = C.load_raw()
    assert old["key"] not in raw["folders"] and raw["folders"][kept["key"]]["slurm"]["max_jobs"] == 7
    assert old["key"] not in {e.path for e in W.entries()} and "Freed " in out.output
    assert kept["home"].is_dir() and kept["work"].is_dir() and kept["clone"].is_dir()
    assert kept["key"] in {e.path for e in W.entries()}
    assert "Nothing to delete" in run("prune").output                 # and it does not come back


def test_without_a_terminal_it_only_lists_and_yes_deletes(env: dict, monkeypatch) -> None:
    old = env["old"]
    shutil.rmtree(old["folder"])
    monkeypatch.setattr(cli, "_at_terminal", lambda: False)
    out = run("prune")
    assert "Nothing was deleted: run this at a terminal to be asked, or with --yes." in out.output
    assert old["home"].is_dir()
    out = run("prune", "--yes", str(old["folder"]))                    # by its old path
    assert out.exit_code == 0 and not old["home"].exists() and not old["clone"].exists()


def test_commits_that_were_never_pushed_are_kept_unless_said(env: dict) -> None:
    old = env["old"]
    src = env["tmp"] / "src"
    subprocess.run(["git", "init", "--quiet", "-b", "main", str(src)], check=True)
    (src / "f").write_text("1")
    subprocess.run(["git", "add", "-A"], cwd=src, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "one"], cwd=src, check=True)
    subprocess.run(["git", "fetch", "--quiet", str(src), "+refs/heads/main:refs/walled/main"], cwd=old["clone"],
                   check=True)
    shutil.rmtree(old["folder"])
    out = run("prune", "--dry-run")
    assert "(1 commit(s) never pushed: this may be the only copy)" in out.output
    out = run("prune", input="y\n\n")                                  # yes to the folder, Enter (no) to the clone
    assert "Also the push clone with commits that were never pushed?" in out.output
    assert f"kept, it holds commits that were never pushed: {old['clone']}" in out.output
    assert old["clone"].is_dir() and not old["home"].exists()
    out = run("prune", "--yes")                                        # --yes alone keeps it too
    assert old["clone"].is_dir() and "kept, it holds commits" in out.output
    out = run("prune", "--yes", "--unpushed")
    assert out.exit_code == 0 and not old["clone"].exists()


def test_older_than_also_offers_a_folder_that_is_there_and_keeps_its_settings(env: dict) -> None:
    old, kept = env["old"], env["kept"]
    long_ago = time.time() - 200 * 86400
    for path in (old["home"], old["home"] / ".claude", old["home"] / ".claude.json", old["work"], old["work"] / "data",
                 old["clone"], *old["clone"].iterdir()):
        os.utime(path, (long_ago, long_ago))
    assert "Nothing to delete" in run("prune", "--older-than", "1y").output
    out = run("prune", "--older-than", "90d", "--dry-run")
    assert f"\n{old['key']}    still there, not used; last used " in out.output and "days ago" in out.output
    assert "Its settings stay, and it stays on the record of walled folders." in out.output
    assert kept["key"] not in out.output and "settings and permissions" not in out.output
    out = run("prune", "--older-than", "90", input="y\n")
    assert out.exit_code == 0, out.output
    assert not old["home"].exists() and not old["work"].exists() and not old["clone"].exists()
    assert C.load_raw()["folders"][old["key"]]["slurm"]["max_jobs"] == 7
    assert old["key"] in {e.path for e in W.entries()} and old["folder"].is_dir()
    # a folder that is gone but was used a week ago is not offered with an age
    shutil.rmtree(kept["folder"])
    assert "none went unused for that long" in run("prune", "--older-than", "90d").output
    assert kept["key"] in run("prune", "--dry-run").output
    assert run("prune", "--older-than", "soon").exit_code != 0
    assert R.age("6w") == 42 * 86400 and R.age("1y") == 365 * 86400 and R.age("30") == R.age("30d")


def test_a_folder_on_a_disk_that_may_not_be_mounted_and_one_in_use_are_left_alone(env: dict, monkeypatch) -> None:
    old, kept = env["old"], env["kept"]
    shutil.rmtree(old["folder"])
    shutil.rmtree(kept["folder"])                                      # 'shared' is empty now: an unmounted disk?
    out = run("prune", "--yes")
    assert out.output.count("cannot tell whether it is gone") == 2 and "its disk may not be mounted" in out.output
    assert old["home"].is_dir() and kept["home"].is_dir() and "Freed 0 kB" in out.output
    (env["tmp"] / "shared" / "another").mkdir()                        # the folder they lay in has content: gone
    monkeypatch.setattr(cli, "_uses_here", lambda path: [4242] if path == old["home"] else [])
    out = run("prune", "--yes")
    assert "Left alone: a box with its home is running on this machine." in out.output
    assert old["home"].is_dir() and not kept["home"].exists()
    # a link in place of a box home is never followed
    monkeypatch.setattr(cli, "_uses_here", lambda path: [])
    precious = env["tmp"] / "precious"
    precious.mkdir()
    shutil.rmtree(old["home"])
    old["home"].symlink_to(precious)
    run("prune", "--yes")
    assert precious.is_dir() and old["home"].is_symlink()


def test_what_walls_moved_put_aside_is_offered_as_a_group(env: dict) -> None:
    aside = env["old"]["home"].with_name(env["old"]["home"].name + ".before-move-20261220-101500")
    aside.mkdir()
    (aside / "f").write_text("z" * 2000)
    out = run("prune", "--dry-run")
    assert "Put aside by 'walls moved --replace'" in out.output and aside.name in out.output
    out = run("prune", input="y\n")
    assert out.exit_code == 0 and not aside.exists() and env["old"]["home"].is_dir()
