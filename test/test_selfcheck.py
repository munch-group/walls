"""Tests that walls refuses to run from a place a box can write (plan step C5)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from walls import config as C
from walls import hostenv, selfcheck
from walls import walled as W
from walls.launch import LaunchError, build_command, prepare

SRC = str(Path(__file__).resolve().parent.parent / "src")


@pytest.fixture
def env(tmp_path, monkeypatch):
    home, proj, other = tmp_path / "home", tmp_path / "proj", tmp_path / "other"
    for d in (home, proj, other / "env" / "lib"):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    monkeypatch.setattr(selfcheck, "ENFORCED", True)
    W.add(other, "folder")
    return {"home": home, "proj": proj, "other": other, "tmp": tmp_path}


def problem(parts, read_write=(), allow=False, also=()):
    return selfcheck.install_problem(hostenv.checker(also), read_write, allow=allow, parts=parts)


def test_an_installation_outside_every_walled_folder_is_fine(env):
    assert problem([("the walls package", "/usr/lib/python3/site-packages/walls"),
                    ("the Python that runs walls", "/usr/bin/python3")]) is None


@pytest.mark.parametrize("what", ["the Python that runs walls", "Python's environment (sys.prefix)",
                                  "the walls package", "the module path entry", "the walls command"])
def test_any_part_in_a_walled_folder_is_refused(env, what):
    why = problem([("the walls package", "/usr/lib/x"), (what, str(env["other"] / "env" / "lib"))])
    assert why and what in why and str(env["other"]) in why and "install.allow_writable" in why


def test_the_folder_being_walled_counts_before_it_is_in_the_record(env):
    """walls from a project's own environment, started in that project for the first time."""
    assert problem([("the walls package", str(env["proj"] / ".pixi" / "lib" / "walls"))])


def test_a_part_reached_through_a_link_into_a_walled_folder_is_refused(env):
    (env["home"] / "venv").symlink_to(env["other"] / "env")
    assert problem([("Python's environment (sys.prefix)", str(env["home"] / "venv"))])


def test_a_module_path_entry_that_does_not_exist_yet_is_checked_too(env):
    """A box can create it."""
    assert problem([("the module path entry", str(env["other"] / "not-there-yet"))])


def test_a_read_write_mount_inside_the_installation_is_refused(env):
    prefix = env["tmp"] / "prefix"
    (prefix / "lib" / "data").mkdir(parents=True)
    why = problem([("Python's environment (sys.prefix)", str(prefix))], read_write=[str(prefix / "lib" / "data")])
    assert why and "read-write mount" in why
    assert problem([("Python's environment (sys.prefix)", str(prefix))], read_write=[str(env["tmp"] / "elsewhere")]) is None


def test_the_setting_switches_the_check_off(env):
    assert problem([("the walls package", str(env["other"] / "x"))], allow=True) is None


def test_the_parts_cover_python_the_package_and_the_module_path(env):
    parts = dict((path, what) for what, path in selfcheck.parts_of_the_installation())
    assert os.path.realpath(sys.executable) in parts and sys.prefix in parts
    assert os.path.join(SRC, "walls") in parts and SRC in parts


def test_relative_module_path_entries_are_taken_from_the_starting_folder(env, monkeypatch):
    monkeypatch.setattr(selfcheck, "START_DIR", "/start/here")
    monkeypatch.setattr(sys, "path", ["", "rel/src", "/abs"])
    assert selfcheck.module_path() == ["/start/here", "/start/here/rel/src", "/abs"]


def test_a_box_is_not_started_from_such_an_installation(env, monkeypatch):
    """The tests themselves run walls from a repository; with that repository walled, no box starts."""
    W.add(Path(SRC).parent, "folder")
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    kw = dict(apptainer="apptainer", aliases=[], host_prompt="", user="u",
              environ={"HOME": str(env["home"]), "PATH": ""})
    launch = build_command(cfg, env["proj"], **kw)
    with pytest.raises(LaunchError, match="a folder a box can write to"):
        prepare(launch)
    cfg["install"]["allow_writable"] = True
    launch = build_command(cfg, env["proj"], **kw)
    with pytest.raises(LaunchError, match="image .* not found"):        # the next check: this one passed
        prepare(launch)



def test_the_folder_a_command_is_typed_in_does_not_count_when_the_box_gets_another(env, monkeypatch):
    """'walls setup' typed in the home folder, with walls installed there: its box gets a folder of walls' own."""
    monkeypatch.chdir(Path(SRC).parent)                                 # the installation is under the current folder
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    kw = dict(apptainer="apptainer", aliases=[], host_prompt="", user="u",
              environ={"HOME": str(env["home"]), "PATH": ""})
    with pytest.raises(LaunchError, match="image .* not found"):        # the next check: this one passed
        prepare(build_command(cfg, env["proj"], **kw))
    from click.testing import CliRunner
    from walls.cli import walls
    out = CliRunner().invoke(walls, ["net", "list"])                    # reads the list only: no box at all
    assert out.exit_code == 0 and "a folder a box can write to" not in out.output, out.output


def test_setup_with_walls_in_the_project_says_how_to_install_it_and_sets_nothing_up(env, monkeypatch):
    from click.testing import CliRunner
    from walls.cli import walls

    def setup():
        return CliRunner().invoke(walls, ["setup", "--no-image"])

    installed = [("the walls package", str(env["proj"] / ".pixi" / "envs" / "default" / "walls"))]
    monkeypatch.setattr(selfcheck, "parts_of_the_installation", lambda: installed)
    out = setup()
    assert out.exit_code == 1 and "the folder you are in" in out.output and selfcheck.INSTALL in out.output
    assert not C.config_path().exists()
    monkeypatch.chdir(env["home"])                                      # never walled, so this counts for nothing
    installed[0] = ("the walls package", str(env["home"] / ".local" / "lib" / "walls"))
    assert setup().exit_code == 0
    installed[0] = ("the walls package", str(env["other"] / "env" / "lib"))
    out = setup()
    assert out.exit_code == 1 and "a folder a box can write" in out.output and "in your home folder" not in out.output


# --- at the start of the command ---------------------------------------------------

def run_walls(env, args, cwd, python_args=(), pythonpath=SRC):
    return subprocess.run([sys.executable, *python_args, "-m", "walls", *args], cwd=cwd, capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL,
                          env={"HOME": str(env["home"]), "WALLS_HOME": str(env["home"] / ".walls"),
                               "PATH": "/usr/bin:/bin", "PYTHONPATH": pythonpath})


def test_python_m_walls_is_refused_because_the_current_folder_is_on_the_module_path(env):
    r = run_walls(env, ["--version"], env["proj"])
    assert r.returncode == 2 and "on Python's module path" in r.stderr
    # python -P exists from 3.11 on; the advice names it only there
    assert ("python -P -m walls" in r.stderr) == (sys.version_info >= (3, 11))


def test_a_planted_click_in_the_current_folder_is_not_imported(env):
    (env["proj"] / "click.py").write_text("raise SystemExit('PLANTED CLICK RAN')\n")
    r = run_walls(env, ["--version"], env["proj"])
    assert "PLANTED CLICK RAN" not in r.stdout + r.stderr and r.returncode == 2


@pytest.mark.skipif(sys.version_info < (3, 11), reason="python -P needs 3.11")
def test_python_P_m_walls_starts(env):
    r = run_walls(env, ["--version"], env["proj"], python_args=["-P"])
    assert r.returncode == 0, r.stderr


def test_the_setting_lets_python_m_walls_start(env):
    (env["home"] / ".walls").mkdir(exist_ok=True)
    (env["home"] / ".walls" / "config.toml").write_text("[install]\nallow_writable = true  # developing walls\n")
    r = run_walls(env, ["--version"], env["proj"])
    assert r.returncode == 0, r.stderr


def test_the_setting_is_read_from_its_own_section_only(env, monkeypatch):
    (env["home"] / ".walls").mkdir(exist_ok=True)
    cfg = env["home"] / ".walls" / "config.toml"
    cfg.write_text("[slurm]\nallow_writable = true\n[install]\nallow_writable = false\n")
    assert selfcheck._allowed() is False
    cfg.write_text("[install]\n# allow_writable = true\n")
    assert selfcheck._allowed() is False
    cfg.write_text("[install]\nallow_writable=true\n")
    assert selfcheck._allowed() is True


def test_importing_the_command_line_in_a_test_run_is_not_refused(env):
    """Only the walls command itself is checked at start, not a program that imports it."""
    code = "import walls.cli; print('imported')"
    r = subprocess.run([sys.executable, "-c", code], cwd=env["proj"], capture_output=True, text=True,
                       env={"HOME": str(env["home"]), "PATH": "/usr/bin:/bin", "PYTHONPATH": SRC})
    assert "imported" in r.stdout, r.stderr


def test_the_setting_of_one_folder_counts_in_that_folder_only(env, monkeypatch):
    """Read by hand at the start, as walls itself writes it; a box started elsewhere is refused as before."""
    raw: dict = {}
    C.set_value(raw, "install.allow_writable", True, folder=str(env["proj"]))
    C.set_value(raw, "slurm.enabled", True, folder=str(env["other"]))
    (env["home"] / ".walls").mkdir(exist_ok=True)
    (env["home"] / ".walls" / "config.toml").write_text(C.dumps(raw))
    monkeypatch.setattr(selfcheck, "START_DIR", os.path.realpath(env["proj"]))
    assert selfcheck._allowed() is True
    monkeypatch.setattr(selfcheck, "START_DIR", os.path.realpath(env["other"]))
    assert selfcheck._allowed() is False
    monkeypatch.setattr(selfcheck, "START_DIR", None)
    assert selfcheck._allowed() is False
    # the same from the command: python -m walls starts in that folder, and in no other
    assert run_walls(env, ["--version"], env["proj"]).returncode == 0
    assert run_walls(env, ["--version"], env["other"]).returncode == 2
    # and what holds for the folder is what the check before a box is given
    assert C.effective(raw, env["proj"])["install"]["allow_writable"] is True
    assert C.effective(raw, env["other"])["install"]["allow_writable"] is False
    assert C.effective(raw)["install"]["allow_writable"] is False


def test_a_folder_name_with_odd_characters_is_read_back(env, monkeypatch):
    odd = env["tmp"] / 'a "quoted" [name]'
    odd.mkdir()
    raw: dict = {}
    C.set_value(raw, "install.allow_writable", True, folder=str(odd))
    (env["home"] / ".walls").mkdir(exist_ok=True)
    (env["home"] / ".walls" / "config.toml").write_text(C.dumps(raw))
    monkeypatch.setattr(selfcheck, "START_DIR", os.path.realpath(odd))
    assert selfcheck._allowed() is True
