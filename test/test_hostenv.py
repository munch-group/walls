"""Tests of what walls hands to programs on the host (plan step C4)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from walls import config as C
from walls import hostenv as H
from walls import walled as W
from walls.launch import build_command


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A home, a walled project (recorded), another walled folder and a clean folder to stand in."""
    home, proj, other, clean = (tmp_path / n for n in ("home", "proj", "other", "clean"))
    for d in (home, proj / "env" / "bin", other / "bin", clean / "bin"):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(clean)
    W.add(proj, "folder")
    W.add(other, "folder")
    return {"home": home, "proj": proj, "other": other, "clean": clean, "tmp": tmp_path}


def plant(folder: Path, name: str, marker: Path) -> Path:
    """Put a program *name* in *folder* that leaves *marker* when it is run."""
    prog = folder / name
    prog.write_text(f"#!/bin/sh\necho ran >> {marker}\nexit 0\n")
    prog.chmod(prog.stat().st_mode | stat.S_IXUSR)
    return prog


# --- the environment -----------------------------------------------------------

def test_only_what_is_on_the_list_is_handed_on(env):
    environ = {"HOME": "/h", "PATH": "/usr/bin", "LANG": "C", "LC_ALL": "C", "TERM": "xterm",
               "APPTAINER_BIND": "/etc:/mnt", "APPTAINER_BINDPATH": "/etc", "SINGULARITY_BIND": "/etc",
               "APPTAINERENV_LD_PRELOAD": "/x.so", "LD_PRELOAD": "/x.so", "BASH_ENV": "/x", "ENV": "/x",
               "GIT_SSH_COMMAND": "evil", "PYTHONPATH": "/x", "SSH_AUTH_SOCK": "/run/agent",
               "APPTAINER_CACHEDIR": "/cache", "APPTAINER_DOCKER_PASSWORD": "pw", "https_proxy": "http://p"}
    box = H.build("box", environ=environ)
    assert set(box) == {"HOME", "PATH", "LANG", "LC_ALL", "TERM", "APPTAINER_CACHEDIR", "https_proxy"}
    assert set(H.build("plain", environ=environ)) == {"HOME", "PATH", "LANG", "LC_ALL", "TERM"}
    git = H.build("git", environ=environ)
    assert git["SSH_AUTH_SOCK"] == "/run/agent" and "GIT_SSH_COMMAND" not in git and "APPTAINER_CACHEDIR" not in git
    assert H.build("image", environ=environ)["APPTAINER_DOCKER_PASSWORD"] == "pw"
    assert "APPTAINER_DOCKER_PASSWORD" not in box


def test_path_loses_the_entries_a_box_can_write(env):
    path = os.pathsep.join([str(env["proj"] / "env" / "bin"), "/usr/bin", "", ".", "rel/bin",
                            str(env["other"] / "bin"), "/bin", str(env["home"] / ".walls" / "home" / "bin")])
    notes: list = []
    built = H.build("plain", environ={"PATH": path}, left_out=notes)
    assert built["PATH"] == "/usr/bin:/bin"
    assert sum("is not used for host programs" in n for n in notes) == 3          # two walled folders, the box home
    assert H.build("plain", environ={"PATH": str(env["proj"])})["PATH"] == H.DEFAULT_PATH


def test_the_current_folder_counts_as_a_place_a_box_can_write(env, monkeypatch):
    """A folder walled for the first time is not in the record yet when bash is asked."""
    fresh = env["tmp"] / "fresh" / "bin"
    fresh.mkdir(parents=True)
    monkeypatch.chdir(fresh.parent)
    assert H.build("plain", environ={"PATH": f"{fresh}:/usr/bin"})["PATH"] == "/usr/bin"


def test_a_path_entry_that_links_into_a_walled_folder_is_dropped(env):
    (env["home"] / "tools").symlink_to(env["proj"] / "env" / "bin")
    assert H.build("plain", environ={"PATH": f"{env['home'] / 'tools'}:/usr/bin"})["PATH"] == "/usr/bin"


def test_a_listed_variable_that_points_into_a_walled_folder_is_left_out(env):
    notes: list = []
    built = H.build("box", environ={"PATH": "/usr/bin", "TMPDIR": str(env["proj"] / "tmp"),
                                    "APPTAINER_CACHEDIR": str(env["other"] / "cache"), "TERM": "xterm"},
                    left_out=notes)
    assert "TMPDIR" not in built and "APPTAINER_CACHEDIR" not in built and built["TERM"] == "xterm"
    assert any("TMPDIR is not handed on" in n for n in notes)


def test_what_walls_sets_itself_is_added_as_it_is(env):
    built = H.build("box", environ={"PATH": "/usr/bin"}, extra={"APPTAINERENV_X": "a,b"})
    assert built["APPTAINERENV_X"] == "a,b"


def test_doctor_hears_of_the_container_variables_that_have_no_effect(env):
    assert H.ignored({"APPTAINER_BIND": "x", "APPTAINERENV_A": "1", "APPTAINER_CACHEDIR": "/c",
                      "SINGULARITY_BINDPATH": "y", "APPTAINER_DOCKER_USERNAME": "u", "HOME": "/h"}) == \
        ["APPTAINERENV_A", "APPTAINER_BIND", "SINGULARITY_BINDPATH"]


# --- programs --------------------------------------------------------------------

def test_a_program_planted_in_a_walled_folder_is_passed_over(env):
    marker = env["tmp"] / "ran"
    plant(env["proj"] / "env" / "bin", "git", marker)
    plant(env["other"] / "bin", "git", marker)
    good = plant(env["clean"].parent / "sysbin", "git", marker) if (env["clean"].parent / "sysbin").mkdir() is None else None
    path = os.pathsep.join([str(env["proj"] / "env" / "bin"), str(env["other"] / "bin"), str(good.parent)])
    assert H.find("git", environ={"PATH": path}) == str(good)
    plant(env["proj"] / "env" / "bin", "only-planted", marker)
    with pytest.raises(H.HostProgramError, match="not found"):
        H.find("only-planted", environ={"PATH": str(env["proj"] / "env" / "bin")})


def test_a_program_that_is_a_link_into_a_walled_folder_is_not_used(env):
    marker = env["tmp"] / "ran"
    planted = plant(env["proj"] / "env" / "bin", "git", marker)
    outside = env["tmp"] / "sysbin"
    outside.mkdir()
    (outside / "git").symlink_to(planted)
    with pytest.raises(H.HostProgramError, match="a folder a box can write to"):
        H.find("git", environ={"PATH": str(outside)})


def test_a_program_named_by_path_in_a_walled_folder_is_refused(env):
    planted = plant(env["proj"] / "env" / "bin", "vim", env["tmp"] / "ran")
    with pytest.raises(H.HostProgramError, match="a folder a box can write to"):
        H.find(str(planted))


def test_the_editor_is_never_one_a_box_planted(env):
    marker = env["tmp"] / "ran"
    planted = env["proj"] / "env" / "bin"
    for name in ("vim", "nano", "vi", "sensible-editor", "which", "myedit"):
        plant(planted, name, marker)
    sysbin = env["tmp"] / "sysbin"
    sysbin.mkdir()
    good = plant(sysbin, "nano", marker)
    path = f"{planted}:{sysbin}"
    assert H.editor_command({"PATH": path}) == [str(good)]                       # EDITOR unset
    # the editor named is a planted one: it is not run, and nothing else in its place
    for value in ("myedit -w", str(planted / "vim")):
        with pytest.raises(H.HostProgramError, match="EDITOR is"):
            H.editor_command({"PATH": path, "EDITOR": value})
    own = plant(sysbin, "ed", marker)
    assert H.editor_command({"PATH": path, "VISUAL": "ed -s"}) == [str(own), "-s"]


# --- at the places that start something --------------------------------------------

def test_bash_for_aliases_does_not_run_what_a_box_planted(env, monkeypatch):
    """~/.bashrc runs programs by name: none of them may come from a walled folder."""
    from walls.shellenv import capture_host_shell
    marker = env["tmp"] / "ran"
    planted = env["proj"] / "env" / "bin"
    plant(planted, "bash", marker)
    plant(planted, "helper", marker)
    (env["home"] / ".bashrc").write_text("helper 2>/dev/null\nalias ll='ls -l'\nPS1=\"${BASH_ENV:-none}${GIT_SSH_COMMAND:-none}> \"\n")
    monkeypatch.setenv("PATH", f"{planted}:{os.environ['PATH']}")
    monkeypatch.setenv("BASH_ENV", str(planted / "helper"))
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil")
    monkeypatch.chdir(env["proj"])
    aliases, prompt = capture_host_shell()
    assert aliases == ["alias ll='ls -l'"] and prompt == "nonenone> "
    assert not marker.exists()


def test_the_box_is_started_with_the_built_environment(env, monkeypatch):
    monkeypatch.setenv("APPTAINER_BIND", "/etc:/mnt")
    monkeypatch.setenv("SINGULARITY_BIND", "/etc:/mnt")
    cfg = C.effective({"shell": {"env_pass": ["TERM", "ODD"]}}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    environ = {**os.environ, "ODD": "a,b", "PATH": f"{env['proj'] / 'env' / 'bin'}:/usr/bin"}
    launch = build_command(cfg, env["proj"], apptainer="/usr/bin/apptainer", aliases=[], host_prompt="",
                           user="u", environ=environ)
    box_env = launch.env()
    assert "APPTAINER_BIND" not in box_env and "SINGULARITY_BIND" not in box_env
    assert box_env["APPTAINERENV_ODD"] == "a,b" and box_env["PATH"] == "/usr/bin"
    assert any("PATH entry" in line for line in launch.left_out)
    sing = build_command(cfg, env["proj"], apptainer="/usr/bin/singularity", aliases=[], host_prompt="",
                         user="u", environ=environ)
    assert sing.env()["SINGULARITYENV_ODD"] == "a,b" and "APPTAINERENV_ODD" not in sing.env()


def test_git_for_push_is_not_one_a_box_planted_and_gets_no_ssh_command(env, monkeypatch):
    from walls import push as U
    marker = env["tmp"] / "ran"
    planted = env["proj"] / "env" / "bin"
    plant(planted, "git", marker)
    monkeypatch.setenv("PATH", f"{planted}:{os.environ['PATH']}")
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/x")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent")
    assert U._git_program() != str(planted / "git") and not marker.exists()
    git_env = U._git_env()
    assert "GIT_SSH_COMMAND" not in git_env and "GIT_CONFIG_GLOBAL" not in git_env
    assert git_env["SSH_AUTH_SOCK"] == "/run/agent" and str(planted) not in git_env["PATH"]


def test_config_edit_starts_the_editor_itself_outside_the_walled_folder(env, monkeypatch):
    from click.testing import CliRunner
    from walls.cli import walls
    marker = env["tmp"] / "ran"
    planted = env["proj"] / "env" / "bin"
    for name in ("vim", "nano", "which"):
        plant(planted, name, marker)
    sysbin = env["tmp"] / "sysbin"
    sysbin.mkdir()
    seen = env["tmp"] / "seen"
    (sysbin / "myed").write_text(f"#!/bin/sh\necho \"$PWD|$1|${{APPTAINER_BIND:-unset}}\" > {seen}\n")
    (sysbin / "myed").chmod(0o755)
    monkeypatch.setenv("PATH", f"{planted}:{sysbin}:/usr/bin:/bin")
    monkeypatch.setenv("EDITOR", "myed")
    monkeypatch.setenv("APPTAINER_BIND", "x")
    monkeypatch.chdir(env["proj"])
    r = CliRunner().invoke(walls, ["config", "edit"])
    assert r.exit_code == 0, r.output
    cwd, arg, bind = seen.read_text().strip().split("|")
    assert cwd == str(env["home"] / ".walls") and arg.endswith("config.toml") and bind == "unset"
    assert not marker.exists()


# --- proxy variables with a login (plan C18a) -------------------------------------

@pytest.mark.parametrize("value", ["http://user:pw@proxy:3128", "http://token@proxy:3128", "user:pw@proxy:3128",
                                   "http://user:p%40w@proxy", "http://user:p/w@proxy:3128", "http:/user:pw@proxy"])
def test_a_proxy_value_with_a_login_is_not_handed_to_a_box(env, value):
    notes: list = []
    environ = {"PATH": "/usr/bin", "https_proxy": value, "HTTP_PROXY": "http://proxy:3128",
               "no_proxy": "a@b,localhost", "ALL_PROXY": value}
    built = H.build("box", environ=environ, left_out=notes)
    assert "https_proxy" not in built and "ALL_PROXY" not in built
    assert built["HTTP_PROXY"] == "http://proxy:3128" and built["no_proxy"] == "a@b,localhost"
    assert sum("holds a login" in n for n in notes) == 2 and not any(value in n for n in notes)
    # a pull, a build and git run on the host and may need the login
    assert H.build("image", environ=environ)["https_proxy"] == value
    assert H.build("git", environ=environ)["https_proxy"] == value


def test_holds_login():
    assert H.holds_login("https_proxy", "http://u:p@h") and H.holds_login("ALL_PROXY", "t@h")
    assert not H.holds_login("https_proxy", "http://h:3128") and not H.holds_login("NO_PROXY", "a@b")
    assert not H.holds_login("EMAIL", "me@example.org")
