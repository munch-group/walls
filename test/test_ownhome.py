"""A box home of its own for each walled folder (`BOXHOME-PLAN.md`)."""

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
    one, two = build(env, {}, env["proj"]), build(env, {}, env["other"])
    assert home_of(one) == str(env["walls"] / "homes" / W.scratch_name(env["proj"]))
    assert home_of(two) == str(env["walls"] / "homes" / W.scratch_name(env["other"])) != home_of(one)
    assert (home_of(one), "home") in one.record                       # on the record: a place a box can write
    assert "paths.home" not in C.known_keys() and "paths.own_home" not in C.known_keys()
    # without a folder there is no home to start a box with
    with pytest.raises(L.LaunchError, match="holds the homes of all"):
        L.build_command(C.effective({"mounts": {"workdir": "/work"}}), env["proj"], apptainer="apptainer", user="u",
                        aliases=[], host_prompt="", environ={"HOME": str(env["home"]), "PATH": "/usr/bin:/bin"})


def test_check_does_not_fail_a_folder_whose_home_is_not_made_yet(env: dict) -> None:
    home = C.own_home_path(env["proj"])
    said = {c.text.split(":")[0]: (c.ok, c.text) for c in P.run_checks(C.effective({}, env["proj"]), env["proj"])}
    assert said["home"][0] is None and "the first box started here makes it" in said["home"][1]
    assert said["work"][0] is False
    assert said["claude code"][0] is None and "missing: run 'walls claude install'" in said["claude code"][1]
    L.make_home(home)
    assert (True, f"home: {home}") in [c[:2] for c in P.run_checks(C.effective({}, env["proj"]), env["proj"])]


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
    own = INFO.render(INFO.Facts(folder="/p", folder_in_box="/p", ))
    assert "belongs to the boxes of" in own


def run(*args: str, input: str = ""):
    return CliRunner().invoke(walls, list(args), input=input)


def test_setup_installs_nothing_and_says_when_claude_is_installed(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: ran.append(cfg["paths"]["home"]) or 0)
    out = run("setup", "--yes", "--no-image", "--network", "all")
    assert out.exit_code == 0 and not ran, out.output
    assert "Claude Code is installed for each folder at its first start there" in out.output
    assert (env["walls"] / "homes").is_dir() and not (env["walls"] / "home").exists()
    assert oct((env["walls"] / "homes").stat().st_mode & 0o777) == "0o700"


def test_claude_install_goes_into_the_home_of_the_folder_it_is_run_in(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    C.save_raw({"apptainer": {"network": "host"}, "mounts": {"workdir": "/work"}})
    seen = []
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: seen.append(cfg["paths"]["home"]) or 0)
    monkeypatch.setattr(P, "update_claude", lambda cfg, **kw: seen.append(cfg["paths"]["home"]) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: True)
    assert run("claude", "install").exit_code == 0 and run("claude", "update").exit_code == 0
    assert seen == [str(C.own_home_path(env["proj"]))] * 2
    # where walls starts no box there is no home to install into
    monkeypatch.chdir(env["home"])
    out = run("claude", "install")
    assert out.exit_code != 0 and "one folder at a time" in out.output and len(seen) == 2


def test_starting_claude_where_it_is_not_installed_offers_to_install_it(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    C.save_raw({"apptainer": {"network": "host"}, "mounts": {"workdir": "/work"}})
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
    cfg = C.effective({}, env["proj"])
    monkeypatch.setattr(cli, "_at_terminal", lambda: False)
    monkeypatch.setattr(P, "claude_installed", lambda c, user=None: False)
    cli._claude_for_this_folder(cfg, ["claude", "-p", "x"], None)
    assert "'walls claude install' in this folder" in capsys.readouterr().err


def test_the_box_that_installs_has_a_work_folder_for_each_home(env: dict) -> None:
    """It writes there and runs programs of its home: with one folder for all, homes would meet in it."""
    one, two = (P.admin_dir(C.effective({}, env[name])) for name in ("proj", "other"))
    assert one != two and one.name == "_walls-admin-" + W.scratch_name(env["proj"])
    assert all(P.is_admin_dir(str(p)) for p in (one, two)) and not P.is_admin_dir(str(env["proj"]))
    launch = P.admin_launch(C.effective({}, env["proj"]), ["true"], apptainer="apptainer", user="u", host_prompt="",
                            environ={"HOME": str(env["home"]), "PATH": "/usr/bin:/bin"})
    assert home_of(launch) == str(C.own_home_path(env["proj"])) and str(launch.cwd) == str(one)


def test_the_homes_are_listed_and_one_is_removed_after_a_question(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "no folder has a box home yet" in run("home", "list").output
    homes = {}
    for name in ("proj", "other"):
        W.add(env[name], "folder")
        homes[name] = C.own_home_path(env[name])
        L.make_home(homes[name])
        (homes[name] / "kept").write_text("x" * 2000)
    stray = env["walls"] / "homes" / "gone-00000000"
    stray.mkdir()
    out = run("home", "list").output
    wide = max(len(homes["proj"].name), len(homes["other"].name), len(stray.name))
    assert f"{homes['proj'].name:<{wide}}  {env['proj']}\n" in out
    assert f"{stray.name:<{wide}}  (folder not known)\n" in out
    assert "(folder missing)" not in out and "walls prune" not in out and "\n\n(folder not known): " in out
    with monkeypatch.context() as patch:                                    # sizes are counted only when asked for
        patch.setattr(cli, "_size", lambda path: pytest.fail("counted the files of a home"))
        assert run("home", "list").output == out and "kB" not in out
    sized = run("home", "list", "--size").output
    assert f"2 kB  {homes['proj'].name:<{wide}}  {env['proj']}\n" in sized and "0 kB  gone-00000000" in sized
    # a folder that is gone: marked, the paths still in one column, and what to do about it below
    env["other"].rename(env["other"].with_name("elsewhere"))
    lines = run("home", "list").output.split("\n")
    assert f"{homes['other'].name:<{wide}}  {env['other']} (folder missing)" in lines
    assert f"{homes['proj'].name:<{wide}}  {env['proj']}" in lines
    assert lines[3] == "" and "walls moved OLD NEW" in lines[5] and "walls prune" in lines[6]
    env["other"].with_name("elsewhere").rename(env["other"])
    stray.rmdir()
    assert len(run("home", "list").output.splitlines()) == 2                # nothing amiss: no hints
    stray.mkdir()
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
