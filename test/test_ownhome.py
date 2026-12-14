"""A box home of its own for each walled folder (`paths.own_home`, `BOXHOME-PLAN.md`)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import cli
from walls import config as C
from walls import info as INFO
from walls import launch as L
from walls import provision as P
from walls import walled as W
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    home = tmp_path / "home"
    proj, other = tmp_path / "shared" / "proj", tmp_path / "shared" / "other"
    for folder in (home, proj, other):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    return {"home": Path(os.path.realpath(home)), "proj": Path(os.path.realpath(proj)),
            "other": Path(os.path.realpath(other)), "walls": Path(os.path.realpath(home)) / ".walls"}


def build(env: dict, raw: dict, folder: Path, **kw):
    raw = {**raw, "mounts": {"workdir": "/work"}}
    return L.build_command(C.effective(raw, folder), folder, apptainer="apptainer", user="u", aliases=[],
                           host_prompt="", environ={"HOME": str(env["home"]), "PATH": "/usr/bin:/bin"}, **kw)


def home_of(launch) -> str:
    return launch.argv[launch.argv.index("--home") + 1].split(":")[0]


def test_each_folder_has_a_home_of_its_own_by_default(env: dict) -> None:
    assert C.DEFAULTS["paths"]["own_home"] is True and "paths.own_home" not in C.GLOBAL_ONLY_KEYS
    one, two = build(env, {}, env["proj"]), build(env, {}, env["other"])
    assert home_of(one) == str(env["walls"] / "homes" / W.scratch_name(env["proj"]))
    assert home_of(two) == str(env["walls"] / "homes" / W.scratch_name(env["other"])) != home_of(one)
    assert (home_of(one), "home") in one.record                       # on the record: a place a box can write
    # what holds for all folders names the shared home; a folder's own settings name its own
    assert C.effective({})["paths"]["home"] == str(env["walls"] / "home")
    assert C.effective({}, env["proj"])["paths"]["own_home"] is True


def test_a_folder_can_be_given_the_shared_home_and_all_folders_too(env: dict) -> None:
    raw: dict = {}
    C.set_value(raw, "paths.own_home", False, folder=str(env["proj"]))
    assert home_of(build(env, raw, env["proj"])) == str(env["walls"] / "home")
    assert home_of(build(env, raw, env["other"])).startswith(str(env["walls"] / "homes"))
    everywhere = {"paths": {"own_home": False}}
    assert home_of(build(env, everywhere, env["other"])) == str(env["walls"] / "home")
    C.set_value(everywhere, "paths.own_home", True, folder=str(env["other"]))
    assert home_of(build(env, everywhere, env["other"])).startswith(str(env["walls"] / "homes"))
    # a shared home somewhere else is still the shared one
    moved = {"paths": {"own_home": False, "home": str(env["home"] / "boxhome")}}
    assert home_of(build(env, moved, env["proj"])) == str(env["home"] / "boxhome")


def test_a_setup_of_an_earlier_version_keeps_the_shared_home_until_it_is_said(env: dict) -> None:
    shared = env["walls"] / "home"
    (shared / ".claude").mkdir(parents=True)                               # Claude Code ran there
    assert C.shared_home_in_use(shared) and C.own_home_undecided({}) and C.own_home({}, env["proj"]) is False
    assert home_of(build(env, {}, env["proj"])) == str(shared)
    assert C.effective({}, env["proj"])["paths"]["own_home"] is False
    said = {"paths": {"own_home": True}}
    assert not C.own_home_undecided(said) and home_of(build(env, said, env["proj"])).startswith(str(env["walls"] / "homes"))
    kept = {"paths": {"own_home": False}}
    assert not C.own_home_undecided(kept) and home_of(build(env, kept, env["proj"])) == str(shared)
    # one folder can go first
    raw: dict = {}
    C.set_value(raw, "paths.own_home", True, folder=str(env["proj"]))
    assert home_of(build(env, raw, env["proj"])).startswith(str(env["walls"] / "homes"))
    assert home_of(build(env, raw, env["other"])) == str(shared) and C.own_home_undecided(raw)
    # a login or a launcher alone counts as in use, a first .bashrc does not
    (shared / ".claude").rmdir()
    (shared / ".bashrc").write_text("")
    assert not C.shared_home_in_use(shared)
    (shared / ".claude.json").write_text("{}")
    assert C.shared_home_in_use(shared)


def test_the_home_is_made_at_the_first_start_and_never_through_a_link(env: dict, tmp_path: Path) -> None:
    home = env["walls"] / "homes" / "x-1"
    assert L.make_home(home) is True and oct(home.stat().st_mode & 0o777) == "0o700"
    assert "$HOME inside the box" in (home / ".bashrc").read_text()
    (home / ".bashrc").write_text("mine\n")
    assert L.make_home(home) is False and (home / ".bashrc").read_text() == "mine\n"     # left as it is
    link = env["walls"] / "homes" / "y-2"
    os.symlink(tmp_path, link)
    with pytest.raises(L.LaunchError, match="a link or not a folder"):
        L.make_home(link)
    (env["walls"] / "homes" / "z-3").write_text("")
    with pytest.raises(L.LaunchError, match="a link or not a folder"):
        L.make_home(env["walls"] / "homes" / "z-3")


def test_every_home_counts_as_a_place_a_box_can_write(env: dict) -> None:
    cfg = C.effective({}, env["proj"])
    places = W.places(cfg)
    assert str(env["walls"] / "homes") in places and str(env["walls"] / "home") in places
    assert cfg["paths"]["home"] in places
    (env["walls"] / "homes" / "elsewhere-0").mkdir(parents=True)
    (env["walls"] / "homes" / "elsewhere-0" / "x.sif").write_text("sif")
    with pytest.raises(L.LaunchError, match="a folder a box can write to"):   # an image in another folder's home
        build(env, {}, env["proj"], image=str(env["walls"] / "homes" / "elsewhere-0" / "x.sif"))


def test_what_claude_is_told_about_its_home(env: dict) -> None:
    own = INFO.render(INFO.Facts(folder="/p", folder_in_box="/p", own_home=True))
    shared = INFO.render(INFO.Facts(folder="/p", folder_in_box="/p"))
    assert "belongs to the boxes of" in own and "All of the user's boxes share" not in own
    assert "All of the user's boxes share" in shared and "belongs to the boxes of" not in shared


def run(*args: str, input: str = ""):
    return CliRunner().invoke(walls, list(args), input=input)


def test_setup_gives_a_new_installation_homes_of_their_own_and_installs_nothing_into_the_shared_one(
        env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: ran.append(cfg["paths"]["home"]) or 0)
    out = run("setup", "--yes", "--no-image", "--network", "all")
    assert out.exit_code == 0, out.output
    assert C.load_raw()["paths"]["own_home"] is True and not ran
    assert "box home: one of its own for each folder" in out.output
    assert "Claude Code is installed for each folder at its first start there" in out.output
    assert "Give each folder" not in run("setup", "--yes", "--no-image").output          # said once


def test_setup_asks_an_earlier_installation_and_keeps_it_as_it_is_by_default(
        env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    (env["walls"] / "home" / ".claude").mkdir(parents=True)
    C.save_raw({"apptainer": {"network": "host"}})
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: True)
    # without a person: left as it is, and said
    out = run("setup", "--yes", "--no-image")
    assert "Left as it is" in out.output and "walls setup --own-home" in out.output
    assert "own_home" not in C.load_raw().get("paths", {})
    # with a person: asked, with what it costs; Enter keeps it
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    out = run("setup", "--no-image", input="\n")
    assert "Give each folder a box home of its own? [y/N]" in out.output
    assert "installed and logged in again in each folder" in out.output and "they are not" in out.output
    assert C.load_raw()["paths"]["own_home"] is False and "one for all boxes" in out.output
    assert "Give each folder" not in run("setup", "--no-image").output                    # not asked again
    # the flag says it outright, in either direction
    assert C.own_home(C.load_raw(), env["proj"]) is False
    out = run("setup", "--yes", "--no-image", "--own-home")
    assert C.load_raw()["paths"]["own_home"] is True and C.own_home(C.load_raw(), env["proj"]) is True
    run("setup", "--yes", "--no-image", "--shared-home")
    assert C.load_raw()["paths"]["own_home"] is False


def test_yes_to_the_question_gives_every_folder_its_own_home(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    (env["walls"] / "home" / ".claude").mkdir(parents=True)
    C.save_raw({"apptainer": {"network": "host"}})
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    out = run("setup", "--no-image", "--no-claude", input="y\n")
    assert C.load_raw()["paths"]["own_home"] is True, out.output
    assert (env["walls"] / "home" / ".claude").is_dir()                                  # nothing is taken away


def test_claude_install_goes_into_the_home_of_the_folder_it_is_run_in(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    C.save_raw({"apptainer": {"network": "host"}, "mounts": {"workdir": "/work"}, "paths": {"own_home": True}})
    seen = []
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: seen.append(cfg["paths"]["home"]) or 0)
    monkeypatch.setattr(P, "update_claude", lambda cfg, **kw: seen.append(cfg["paths"]["home"]) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: True)
    assert run("claude", "install").exit_code == 0 and run("claude", "update").exit_code == 0
    assert seen == [str(C.own_home_path(env["proj"]))] * 2
    # a folder with the shared home: there
    run("config", "set", "paths.own_home", "false")
    assert run("claude", "install").exit_code == 0 and seen[-1] == str(env["walls"] / "home")
    run("config", "unset", "paths.own_home")
    # where walls starts no box there is no home to install into
    monkeypatch.chdir(env["home"])
    out = run("claude", "install")
    assert out.exit_code != 0 and "one folder at a time" in out.output and len(seen) == 3
    # with one home for all boxes it works from anywhere, as before
    run("config", "set", "paths.own_home", "false", "--global")
    assert run("claude", "install").exit_code == 0 and seen[-1] == str(env["walls"] / "home")


def test_starting_claude_where_it_is_not_installed_offers_to_install_it(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    C.save_raw({"apptainer": {"network": "host"}, "mounts": {"workdir": "/work"}, "paths": {"own_home": True}})
    cfg = C.effective(C.load_raw(), env["proj"])
    installed, asked = [], []
    monkeypatch.setattr(cli, "_install_claude", lambda c, net=None: installed.append(c["paths"]["home"]) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda c, user=None: False)
    # another command, or no terminal: nothing is asked
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setattr(cli.click, "confirm", lambda text, default=True: asked.append(text) or True)
    cli._claude_for_this_folder(cfg, ["bash"], None)
    cli._claude_for_this_folder(cfg, [], None)
    assert not asked and not installed
    cli._claude_for_this_folder(cfg, ["claude", "--continue"], None)
    assert len(asked) == 1 and "not installed in the box home of this folder" in asked[0]
    assert installed == [str(C.own_home_path(env["proj"]))]
    # declined: the box is started all the same
    monkeypatch.setattr(cli.click, "confirm", lambda text, default=True: False)
    cli._claude_for_this_folder(cfg, ["claude"], None)
    assert len(installed) == 1
    # installed: nothing is asked
    monkeypatch.setattr(P, "claude_installed", lambda c, user=None: True)
    monkeypatch.setattr(cli.click, "confirm", lambda text, default=True: asked.append(text) or True)
    cli._claude_for_this_folder(cfg, ["claude"], None)
    assert len(asked) == 1


def test_without_a_terminal_it_is_said_and_the_box_goes_on(env: dict, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    cfg = C.effective({"paths": {"own_home": True}}, env["proj"])
    monkeypatch.setattr(cli, "_at_terminal", lambda: False)
    monkeypatch.setattr(P, "claude_installed", lambda c, user=None: False)
    cli._claude_for_this_folder(cfg, ["claude", "-p", "x"], None)
    assert "'walls claude install' in this folder" in capsys.readouterr().err


def test_the_box_that_installs_has_a_work_folder_for_each_home(env: dict) -> None:
    """It writes there and runs programs of its home: with one folder for all, homes would meet in it."""
    one, two = (P.admin_dir(C.effective({}, env[name])) for name in ("proj", "other"))
    shared = P.admin_dir(C.effective({"paths": {"own_home": False}}, env["proj"]))
    assert one != two and one.name == "_walls-admin-" + W.scratch_name(env["proj"])
    assert shared == env["walls"] / "work" / "_walls-admin" == P.admin_dir(C.effective({}))
    assert all(P.is_admin_dir(str(p)) for p in (one, two, shared)) and not P.is_admin_dir(str(env["proj"]))
    launch = P.admin_launch(C.effective({}, env["proj"]), ["true"], apptainer="apptainer", user="u", host_prompt="",
                            environ={"HOME": str(env["home"]), "PATH": "/usr/bin:/bin"})
    assert home_of(launch) == str(C.own_home_path(env["proj"])) and str(launch.cwd) == str(one)


def test_the_homes_are_listed_and_one_is_removed_after_a_question(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "no folder has a box home of its own yet" in run("home", "list").output
    homes = {}
    for name in ("proj", "other"):
        W.add(env[name], "folder")
        homes[name] = C.own_home_path(env[name])
        L.make_home(homes[name])
        (homes[name] / "kept").write_text("x" * 2000)
    stray = env["walls"] / "homes" / "gone-00000000"
    stray.mkdir()
    out = run("home", "list").output
    assert f"{homes['proj'].name}  {env['proj']}" in out and f"{homes['other'].name}  {env['other']}" in out
    assert "gone-00000000  (its folder is not known" in out and "2 kB" in out and "shared home" not in out
    # of the current folder, asked first, default no
    out = run("home", "remove", input="\n")
    assert out.exit_code != 0 and "Delete it? [y/N]" in out.output and "nothing was deleted" in out.output
    assert str(env["proj"]) in out.output and "its login and its conversations" in out.output
    assert (homes["proj"] / "kept").exists()
    out = run("home", "remove", input="y\n")
    assert out.exit_code == 0 and not homes["proj"].exists() and homes["other"].exists(), out.output
    assert env["proj"].is_dir()                                             # the folder itself is not touched
    assert str(homes["proj"]) not in [e.path for e in W.entries()]
    # of another folder by its path, and of a home without a folder by its name
    assert run("home", "remove", str(env["other"]), "--yes").exit_code == 0 and not homes["other"].exists()
    assert run("home", "remove", "gone-00000000", "--yes").exit_code == 0 and not stray.exists()
    out = run("home", "remove")
    assert out.exit_code != 0 and "there is no box home for" in out.output


def test_a_home_is_not_removed_through_a_link_or_while_a_box_has_it(env: dict, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("x")
    root = env["walls"] / "homes"
    root.mkdir(parents=True)
    os.symlink(outside, root / W.scratch_name(env["proj"]))                 # a link where the home would be
    out = run("home", "remove", "--yes")
    assert out.exit_code != 0 and (outside / "precious").exists()
    os.remove(root / W.scratch_name(env["proj"]))
    home = C.own_home_path(env["proj"])
    L.make_home(home)
    os.symlink(outside, home / "link")                                      # a link inside it is removed, not followed
    monkeypatch.setattr(cli, "_uses_here", lambda path: [4242])
    out = run("home", "remove", "--yes")
    assert out.exit_code != 0 and "is running on this machine (process 4242)" in out.output and home.exists()
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(env["home"]))
    monkeypatch.setenv("WALLS_HOME", str(env["walls"]))
    monkeypatch.chdir(env["proj"])
    assert run("home", "remove", "--yes").exit_code == 0 and not home.exists() and (outside / "precious").exists()


def test_a_running_process_that_names_the_home_is_found(env: dict) -> None:
    import subprocess
    import sys

    home = C.own_home_path(env["proj"])
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--home", f"{home}:/home/u"])
    try:
        assert child.pid in cli._uses_here(home) and cli._uses_here(Path(str(home) + "-other")) == []
    finally:
        child.kill()
        child.wait()
