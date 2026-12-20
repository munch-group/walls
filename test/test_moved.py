"""``walls moved``: what walls keeps for a folder by its path, carried over after the folder was moved."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import moved as M
from walls import push as P
from walls import walled as W
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A home of the test's own, and a walled folder with settings, a box home, conversations and a push clone."""
    home = tmp_path / "home"
    old = tmp_path / "shared" / "proj"
    old.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(old)
    key = C.folder_key(old)
    assert run("config", "set", "slurm.max_jobs", "7").exit_code == 0
    assert run("net", "allow", "--yes", "example.org").exit_code == 0
    W.add(key, "folder", again=True)
    box_home = C.own_home_path(key)
    (box_home / ".claude" / "projects" / M.projects_name(key)).mkdir(parents=True)
    (box_home / ".claude" / "projects" / M.projects_name(key) / "talk.jsonl").write_text("{}\n")
    (box_home / ".claude.json").write_text("{}")
    work = C.expand(C.effective(C.load_raw())["paths"]["work"]) / W.scratch_name(key)
    work.mkdir(parents=True)
    clone = P.clone_path_of(key)
    clone.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--bare", str(clone)], check=True)
    P.set_source(clone, key)
    monkeypatch.chdir(tmp_path)
    return {"home": home, "old": old, "key": key, "box_home": box_home, "clone": clone, "work": work,
            "new": tmp_path / "shared" / "renamed"}


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(walls, list(args), input=input)


def test_a_moved_folder_keeps_its_settings_home_conversations_and_push_clone(env: dict) -> None:
    old, new, key = env["old"], env["new"], env["key"]
    listed = run("moved")
    assert "every folder walls keeps something for is where it was" in listed.output
    os.rename(old, new)
    to = C.folder_key(new)
    listed = run("moved")
    assert f"{key}   gone; walls keeps settings, a box home, a push clone" in listed.output
    out = run("moved", str(old), str(new), input="\n")                # Enter: no
    assert out.exit_code != 0 and "nothing was changed" in out.output and env["box_home"].is_dir()
    assert "its settings and permissions" in out.output and "its box home" in out.output and "its push clone" in out.output
    out = run("moved", str(old), str(new), input="y\n")
    assert out.exit_code == 0, out.output
    raw = C.load_raw()
    assert key not in raw["folders"] and raw["folders"][to]["slurm"]["max_jobs"] == 7
    assert C.effective(raw, to)["network"]["allow"] == ["example.org:443"]
    new_home = C.own_home_path(to)
    assert not env["box_home"].exists() and (new_home / ".claude.json").is_file()
    assert (new_home / ".claude" / "projects" / M.projects_name(to) / "talk.jsonl").is_file()
    assert not (new_home / ".claude" / "projects" / M.projects_name(key)).exists()
    assert not env["clone"].exists() and P._setting(P.clone_path_of(to), "walls.source") == [to]
    assert not env["work"].exists() and (env["work"].parent / W.scratch_name(to)).is_dir()
    record = {e.path for e in W.entries() if e.kind == "folder"}
    assert to in record and key in record and f"walls config walled --drop {key}" in out.output   # the old one stays
    again = run("moved", str(old), str(new), "--yes")                 # done once: nothing is left to carry over
    assert again.exit_code != 0 and "that could be carried over" in again.output


def test_the_new_place_is_the_current_folder_by_default_and_folders_inside_go_along(env: dict, monkeypatch) -> None:
    old, new, key = env["old"], env["new"], env["key"]
    inner = old / "sub"
    inner.mkdir()
    monkeypatch.chdir(inner)
    assert run("config", "set", "slurm.max_jobs", "3").exit_code == 0
    monkeypatch.chdir(old.parent)
    os.rename(old, new)
    monkeypatch.chdir(new)
    out = run("moved", str(old), "--yes")
    assert out.exit_code == 0 and "(and 1 walled folder(s) inside it)" in out.output
    table = C.load_raw()["folders"]
    assert table[C.folder_key(new / "sub")]["slurm"]["max_jobs"] == 3 and C.folder_key(inner) not in table


def test_what_is_refused(env: dict, tmp_path: Path) -> None:
    old, new = env["old"], env["new"]
    out = run("moved", str(old), str(tmp_path / "nowhere"), "--yes")
    assert out.exit_code != 0 and "is not a folder that exists" in out.output
    new.mkdir()
    out = run("moved", str(old), str(new), "--yes")                    # not moved at all: a copy is a new folder
    assert out.exit_code != 0 and "is still there" in out.output
    out = run("moved", str(tmp_path / "never"), str(new), "--yes")
    assert out.exit_code != 0 and "walls keeps nothing for a folder at" in out.output
    new.rmdir()
    os.rename(old, new)
    out = run("moved", str(old), str(env["home"]), "--yes")            # no box is started in the home folder
    assert out.exit_code != 0 and "walls starts no box in" in out.output
    assert env["box_home"].is_dir() and env["key"] in C.load_raw()["folders"]


def test_a_box_home_made_at_the_new_place_is_put_aside_only_when_asked(env: dict) -> None:
    old, new, key = env["old"], env["new"], env["key"]
    os.rename(old, new)
    to = C.folder_key(new)
    fresh = C.own_home_path(to)                                        # a box was started there already
    fresh.mkdir(parents=True)
    (fresh / "fresh").write_text("")
    out = run("moved", str(old), str(new), "--yes")
    assert out.exit_code != 0 and "walls keeps something for the new place already" in out.output
    assert str(fresh) in out.output and "--replace" in out.output and env["box_home"].is_dir()
    out = run("moved", str(old), str(new), "--yes", "--replace")
    assert out.exit_code == 0, out.output
    assert (fresh / ".claude.json").is_file() and not (fresh / "fresh").exists()
    aside = [p for p in fresh.parent.iterdir() if ".before-move-" in p.name]
    assert len(aside) == 1 and (aside[0] / "fresh").is_file()         # nothing deleted


def test_a_link_left_at_the_old_place_is_no_obstacle(env: dict) -> None:
    old, new = env["old"], env["new"]
    os.rename(old, new)
    os.symlink(new, old)
    out = run("moved", str(old), str(new), "--yes")
    assert out.exit_code == 0, out.output
    assert C.folder_key(new) in C.load_raw()["folders"]
