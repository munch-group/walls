"""Tests of the rules for what a box may get mounted (plan step C3)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from walls import config as C
from walls import walled as W
from walls.launch import LaunchError, build_command, prepare


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A home with ``WALLS_HOME`` in it, a project folder and a secret outside both."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    secret = home / "secret"
    for d in (home, proj, secret):
        d.mkdir(parents=True)
    (secret / "key").write_text("k")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    return {"home": home, "proj": proj, "secret": secret, "tmp": tmp_path}


def build(env, cfg=None, path="", **kw):
    cfg = C.effective(cfg or {}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"          # a folder under /tmp cannot be mounted at its own path
    kw.setdefault("environ", {"HOME": str(env["home"]), "PATH": path})
    return build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="", user="u", **kw)


def sources(launch):
    """The host side of every bind of the launch."""
    argv = launch.argv
    return [v.split(":")[0] for f, v in zip(argv, argv[1:]) if f == "--bind"]


# --- host PATH ---------------------------------------------------------------

def test_a_path_entry_that_a_box_linked_out_of_its_folder_is_not_mounted(env):
    (env["proj"] / "env").mkdir()
    (env["proj"] / "env" / "bin").symlink_to(env["secret"])
    launch = build(env, path=str(env["proj"] / "env" / "bin"))
    assert str(env["secret"]) not in sources(launch) and str(env["home"]) not in sources(launch)
    assert any("leads out" in w and str(env["proj"]) in w for w in launch.warnings)
    assert not launch.path_entries


def test_the_same_when_the_link_was_prepared_in_another_walled_folder(env):
    """The record knows the other folder: a box there shares the box home with this one."""
    other = env["tmp"] / "shared" / "other"
    (other / "env").mkdir(parents=True)
    (other / "env" / "bin").symlink_to(env["secret"])
    W.add(other, "folder")
    launch = build(env, path=str(other / "env" / "bin"))
    assert str(env["secret"]) not in sources(launch)
    assert any("leads out" in w for w in launch.warnings)


def test_a_link_inside_a_walled_folder_that_stays_inside_is_followed(env):
    other = env["tmp"] / "shared" / "other"
    (other / "real" / "bin").mkdir(parents=True)
    (other / "env").symlink_to(other / "real")
    W.add(other, "folder")
    launch = build(env, path=str(other / "env" / "bin"))
    assert str(other / "real") in sources(launch) and not launch.warnings


def test_the_users_own_link_into_a_walled_folder_is_followed(env):
    """`~/X` linked to a project: an environment activated through it still works."""
    (env["proj"] / "env" / "bin").mkdir(parents=True)
    (env["home"] / "X").symlink_to(env["proj"])
    launch = build(env, path=str(env["home"] / "X" / "env" / "bin"))
    assert launch.path_entries == [str(env["proj"] / "env" / "bin")] and not launch.warnings


def test_but_not_when_a_box_made_the_next_part_a_link_out(env):
    (env["proj"] / "env").mkdir()
    (env["proj"] / "env" / "bin").symlink_to(env["secret"])
    (env["home"] / "X").symlink_to(env["proj"])
    launch = build(env, path=str(env["home"] / "X" / "env" / "bin"))
    assert str(env["secret"]) not in sources(launch) and any("leads out" in w for w in launch.warnings)


def test_a_path_entry_outside_every_walled_folder_is_followed_as_before(env):
    tools = env["tmp"] / "opt" / "tools" / "bin"
    tools.mkdir(parents=True)
    (env["home"] / "t").symlink_to(tools)
    launch = build(env, path=str(env["home"] / "t"))
    assert str(tools.parent) in sources(launch) and not launch.warnings


@pytest.mark.parametrize("name", ["a,b", "a\\b", 'a"b', "a\nb"])
def test_a_path_entry_with_a_separator_in_its_name_is_skipped(env, name):
    odd = env["tmp"] / "opt" / name / "bin"
    odd.mkdir(parents=True)
    launch = build(env, path=str(odd))
    assert not any(name in s for s in sources(launch))
    assert any("skipped" in w for w in launch.warnings)
    assert not any("\n" in w for w in launch.warnings)           # the name is shown made harmless


def test_a_path_entry_that_resolves_to_a_name_with_a_comma_is_skipped(env):
    """A box makes `x,<other folder>` and a link to it: the bind would be split at the comma."""
    odd = env["tmp"] / "opt" / f"x,{env['secret']}"
    (odd / "bin").mkdir(parents=True)
    (env["tmp"] / "opt" / "plain").symlink_to(odd / "bin")
    launch = build(env, path=str(env["tmp"] / "opt" / "plain"))
    assert not any("," in s for s in sources(launch)) and any("a comma" in w for w in launch.warnings)


# --- mounts the user asks for --------------------------------------------------

@pytest.mark.parametrize("how", ["extra_ro", "extra_rw", "mounts.ro", "mounts.rw"])
def test_a_mount_reached_through_a_link_in_a_walled_folder_is_refused(env, how):
    (env["proj"] / "data").symlink_to(env["secret"])
    given = str(env["proj"] / "data")
    with pytest.raises(LaunchError, match="reached through a link") as exc:
        if how.startswith("extra"):
            build(env, **{how: [given]})
        else:
            build(env, cfg={"mounts": {how.split(".")[1]: [given]}})
    assert str(env["secret"]) in str(exc.value)                  # the message gives the real path


def test_a_mount_through_the_users_own_link_is_fine(env):
    data = env["tmp"] / "data"
    data.mkdir()
    (env["home"] / "d").symlink_to(data)
    assert str(data) in sources(build(env, extra_ro=[str(env["home"] / "d")]))


def test_a_link_in_a_read_write_mount_of_the_same_launch_counts(env):
    shared = env["tmp"] / "rwdata"
    shared.mkdir()
    (shared / "x").symlink_to(env["secret"])
    with pytest.raises(LaunchError, match="reached through a link"):
        build(env, extra_rw=[str(shared)], extra_ro=[str(shared / "x")])


@pytest.mark.parametrize("name", ["a,b", "a:b", "a\\b"])
def test_a_mount_with_a_separator_in_its_name_is_refused(env, name):
    odd = env["tmp"] / name
    odd.mkdir()
    with pytest.raises(LaunchError, match="in its path"):
        build(env, extra_ro=[str(odd)])


def test_a_walled_folder_with_a_separator_in_its_name_is_refused(env):
    odd = env["tmp"] / "shared" / "a,b"
    odd.mkdir()
    cfg = C.effective({}, str(odd))
    cfg["mounts"]["workdir"] = "/work"
    with pytest.raises(LaunchError, match="a comma"):
        build_command(cfg, odd, apptainer="apptainer", aliases=[], host_prompt="", user="u",
                      environ={"HOME": str(env["home"]), "PATH": ""})


@pytest.mark.parametrize("target", ["/run/munge", "/run"])
def test_the_munge_socket_is_never_mounted_also_without_slurm_access(env, target):
    if not os.path.isdir(target):
        pytest.skip(f"no {target} here")
    with pytest.raises(LaunchError, match="/run/munge"):
        build(env, extra_ro=[target])


def test_walls_own_folder_is_never_mounted(env):
    inner = env["home"] / ".walls" / "slurm"
    inner.mkdir(parents=True)
    with pytest.raises(LaunchError, match="walls' own folder"):
        build(env, extra_ro=[str(inner)])
    with pytest.raises(LaunchError, match="walls' own folder"):
        build(env, extra_ro=[str(env["home"])])


def test_a_folder_inside_walls_home_is_not_walled(env):
    inner = env["home"] / ".walls" / "home" / "project"
    inner.mkdir(parents=True)
    cfg = C.effective({}, str(inner))
    cfg["mounts"]["workdir"] = "/work"
    with pytest.raises(LaunchError, match="walls' own folder"):
        build_command(cfg, inner, apptainer="apptainer", aliases=[], host_prompt="", user="u",
                      environ={"HOME": str(env["home"]), "PATH": ""})


def test_a_path_mount_around_the_munge_socket_is_skipped(env, monkeypatch):
    monkeypatch.setattr(W, "NEVER_MOUNTED", (str(env["tmp"] / "opt" / "munge"),))
    (env["tmp"] / "opt" / "munge" / "bin").mkdir(parents=True)
    launch = build(env, path=str(env["tmp"] / "opt" / "munge" / "bin"))
    assert not any("munge" in s for s in sources(launch)) and any("never put into a box" in w for w in launch.warnings)


# --- the last look ---------------------------------------------------------------

def test_a_mount_that_became_a_link_after_the_command_was_built_stops_the_launch(env, monkeypatch):
    data = env["tmp"] / "data"
    data.mkdir()
    launch = build(env, extra_ro=[str(data)])
    monkeypatch.setattr("walls.launch.private_pid_supported", lambda: True)
    launch.image.parent.mkdir(parents=True, exist_ok=True)
    launch.image.write_text("sif")
    data.rmdir()
    data.symlink_to(env["secret"])
    with pytest.raises(LaunchError, match="is now a link or gone"):
        prepare(launch)


# --- variables --------------------------------------------------------------------

def test_a_value_that_env_would_split_goes_through_apptainers_environment(env):
    cfg = {"shell": {"env_pass": ["A", "B", "C"]}}
    launch = build(env, cfg=cfg, environ={"HOME": str(env["home"]), "PATH": "", "A": "plain:1",
                                          "B": "x,PATH=/evil", "C": "line\nbreak"})
    envs = [v for f, v in zip(launch.argv, launch.argv[1:]) if f == "--env"]
    assert "A=plain:1" in envs and not any(v.startswith(("B=", "C=")) for v in envs)
    assert launch.environ == {"APPTAINERENV_B": "x,PATH=/evil"}
    assert launch.env()["APPTAINERENV_B"] == "x,PATH=/evil"
    assert any("C is not passed" in w for w in launch.warnings)
