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


# --- settings ------------------------------------------------------------------------

def _cli(env, monkeypatch, *args):
    from click.testing import CliRunner
    from walls.cli import walls
    monkeypatch.chdir(env["proj"])
    return CliRunner().invoke(walls, list(args))


@pytest.mark.parametrize("command", ["set", "add"])
@pytest.mark.parametrize("key", ["mounts.ro", "mounts.rw"])
def test_config_refuses_a_mount_named_through_a_link_in_a_walled_folder(env, monkeypatch, command, key):
    """The configuration stores the real path: the link has to be seen when the setting is made."""
    (env["proj"] / "data").symlink_to(env["secret"])
    r = _cli(env, monkeypatch, "config", command, key, "data")
    assert r.exit_code != 0 and "reached through a link" in r.output, r.output
    assert str(env["secret"]) not in str(C.load_raw())


def test_config_takes_a_real_folder_and_one_through_the_users_own_link(env, monkeypatch):
    (env["proj"] / "real").mkdir()
    data = env["tmp"] / "data"
    data.mkdir()
    (env["home"] / "d").symlink_to(data)
    assert _cli(env, monkeypatch, "config", "add", "mounts.ro", "real").exit_code == 0
    assert _cli(env, monkeypatch, "config", "add", "mounts.ro", str(env["home"] / "d")).exit_code == 0
    assert C.effective(C.load_raw(), str(env["proj"]))["mounts"]["ro"] == [str(env["proj"] / "real"), str(data)]


def test_config_refuses_a_folder_option_named_through_such_a_link(env, monkeypatch):
    other = env["tmp"] / "other"
    other.mkdir()
    (env["proj"] / "there").symlink_to(other)
    r = _cli(env, monkeypatch, "config", "set", "slurm.enabled", "true", "--folder", "there")
    assert r.exit_code != 0 and "reached through a link" in r.output, r.output
    assert _cli(env, monkeypatch, "config", "unset", "slurm.enabled", "--folder", "there").exit_code == 0


@pytest.mark.parametrize("key", ["paths.home", "paths.work", "paths.images"])
def test_walls_own_folders_cannot_be_set_into_a_walled_folder(env, monkeypatch, key):
    W.add(env["proj"], "folder")
    r = _cli(env, monkeypatch, "config", "set", key, str(env["proj"] / "x"), "--global")
    assert r.exit_code != 0 and "a folder a box can write to" in r.output, r.output
    assert _cli(env, monkeypatch, "config", "set", key, str(env["tmp"] / "elsewhere"), "--global").exit_code == 0


def test_a_configured_mount_that_a_box_later_made_a_link_stops_the_launch(env, monkeypatch):
    (env["proj"] / "data").mkdir()
    assert _cli(env, monkeypatch, "config", "add", "mounts.rw", "data").exit_code == 0
    (env["proj"] / "data").rmdir()
    (env["proj"] / "data").symlink_to(env["secret"])
    cfg = C.effective(C.load_raw(), str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    with pytest.raises(LaunchError, match="reached through a link"):
        build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="", user="u",
                      environ={"HOME": str(env["home"]), "PATH": ""})


# --- the image -------------------------------------------------------------------------

def test_an_image_in_the_walled_folder_is_refused(env):
    (env["proj"] / "env.sif").write_text("sif")
    with pytest.raises(LaunchError, match="a folder a box can write to") as exc:
        build(env, image=str(env["proj"] / "env.sif"))
    assert "images folder" in str(exc.value)


def test_an_image_in_another_walled_folder_or_the_box_home_is_refused(env):
    other = env["tmp"] / "other"
    other.mkdir()
    (other / "x.sif").write_text("sif")
    W.add(other, "folder")
    with pytest.raises(LaunchError, match="a folder a box can write to"):
        build(env, image=str(other / "x.sif"))
    with pytest.raises(LaunchError, match="a folder a box can write to"):
        build(env, image=str(env["home"] / ".walls" / "home" / "x.sif"))


def test_an_image_that_is_a_folder_is_refused(env):
    (env["tmp"] / "img.sif").mkdir()
    with pytest.raises(LaunchError, match="is not a file"):
        build(env, image=str(env["tmp"] / "img.sif"))


def test_apptainer_gets_the_real_path_of_an_image_named_through_a_link(env):
    real = env["tmp"] / "store" / "a.sif"
    real.parent.mkdir()
    real.write_text("sif")
    (env["home"] / "a.sif").symlink_to(real)
    launch = build(env, image=str(env["home"] / "a.sif"))
    assert launch.image == real and str(real) in launch.argv


def test_an_image_that_became_a_folder_stops_the_launch(env, monkeypatch):
    launch = build(env)
    monkeypatch.setattr("walls.launch.private_pid_supported", lambda: True)
    launch.image.mkdir(parents=True)
    with pytest.raises(LaunchError, match="not a file of its own"):
        prepare(launch)


def test_image_use_and_the_setting_refuse_an_image_a_box_can_write(env, monkeypatch):
    (env["proj"] / "env.sif").write_text("sif")
    for args in (["image", "use", "./env.sif"], ["config", "set", "image.default", str(env["proj"] / "env.sif")]):
        r = _cli(env, monkeypatch, *args)
        assert r.exit_code != 0 and "a folder a box can write to" in r.output, r.output


def test_an_image_is_not_pulled_or_built_into_a_walled_folder(env, monkeypatch):
    from walls import images as I
    monkeypatch.chdir(env["proj"])
    W.add(env["proj"], "folder")
    cfg = C.effective({}, str(env["proj"]))
    monkeypatch.setattr(I, "find_apptainer", lambda cfg: "apptainer")
    for make in (lambda: I.pull_command(cfg, "docker://x", str(env["proj"] / "new.sif")),
                 lambda: I.build_command(cfg, "def", str(env["proj"] / "new.sif"))):
        with pytest.raises(LaunchError, match="a folder a box can write to"):
            make()
    assert I.pull_command(cfg, "docker://x", "plain")[-2].endswith("/.walls/images/plain.sif")
