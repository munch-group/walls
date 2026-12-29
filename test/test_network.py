"""A box without network: the setting apptainer.network = none (plan C13a)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import cli as cli_module
from walls import config as C
from walls import provision as P
from walls.cli import walls
from walls.launch import LaunchError, build_command


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    return {"home": home, "proj": proj}


def launch(env: dict, raw: dict, environ: dict | None = None, **kw):
    cfg = C.effective({"mounts": {"workdir": "/work"}, **raw}, str(env["proj"]))
    base = {"HOME": str(env["home"]), "PATH": "/usr/bin"}
    return build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="",
                         environ={**base, **(environ or {})}, **kw)


def test_the_setting(env: dict) -> None:
    assert C.DEFAULTS["apptainer"]["network"] == "host" and "apptainer.network" not in C.GLOBAL_ONLY_KEYS
    run = CliRunner().invoke
    assert run(walls, ["config", "set", "apptainer.network", "none"]).exit_code == 0          # one folder
    assert C.effective(C.load_raw(), None)["apptainer"]["network"] == "host"
    assert C.effective(C.load_raw(), os.getcwd())["apptainer"]["network"] == "none"
    assert run(walls, ["config", "unset", "apptainer.network"]).exit_code == 0
    assert run(walls, ["config", "set", "apptainer.network", "off", "--global"]).exit_code != 0
    said = run(walls, ["config", "set", "apptainer.network", "none", "--global"])
    assert said.exit_code == 0 and "keeps its network" in said.output and "walls slurm jobs" in said.output
    assert "keeps its network" not in run(walls, ["config", "set", "apptainer.network", "host", "--global"]).output


def test_a_box_and_the_job_of_a_box_have_no_network(env: dict) -> None:
    with_net = launch(env, {})
    assert "--net" not in with_net.argv
    none = launch(env, {"apptainer": {"network": "none", "extra_args": ["--nv"]}})
    for argv in (none.argv, none.box_argv):          # box_argv is what a job's box is started from
        at = argv.index("--net")
        assert argv[at:at + 3] == ["--net", "--network", "none"] and at < argv.index("--nv") < argv.index(str(none.image))


@pytest.mark.parametrize("arg", [["--net"], ["--network", "bridge"], ["--network=bridge"], ["--dns", "1.1.1.1"],
                                 ["--network-args", "x=y"]])
def test_extra_arguments_cannot_bring_the_network_back(env: dict, arg: list) -> None:
    with pytest.raises(LaunchError, match="cannot be combined"):
        launch(env, {"apptainer": {"network": "none", "extra_args": arg}})
    launch(env, {"apptainer": {"extra_args": arg}})   # fine with network


def test_the_proxy_variables_are_left_out(env: dict) -> None:
    environ = {"https_proxy": "http://proxy:3128", "NO_PROXY": "localhost"}
    raw = {"shell": {"env_pass": ["https_proxy"]}}
    there = launch(env, raw, environ, pass_env=True)
    assert there.env()["https_proxy"] == "http://proxy:3128" and "https_proxy=http://proxy:3128" in there.argv
    gone = launch(env, {**raw, "apptainer": {"network": "none"}}, environ, pass_env=True)
    assert "https_proxy" not in gone.env() and "NO_PROXY" not in gone.env()
    assert not any("proxy:3128" in a for a in gone.argv)


def test_the_installer_needs_a_flag_and_a_yes(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setattr(P, "install_claude", lambda cfg: ran.append(cfg["apptainer"]["network"]) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(ran))     # there once the stand-in ran
    monkeypatch.setattr(P, "update_claude", lambda cfg: ran.append(cfg["apptainer"]["network"]) or 0)
    run = CliRunner().invoke
    assert run(walls, ["config", "set", "apptainer.network", "none", "--global"]).exit_code == 0
    for command in ("install", "update"):
        refused = run(walls, ["claude", command])
        assert refused.exit_code != 0 and "--with-network" in refused.output and not ran
        no = run(walls, ["claude", command, "--with-network"], input="n\n")
        assert no.exit_code != 0 and "earlier box may have written" in no.output and not ran
        yes = run(walls, ["claude", command, "--with-network"], input="y\n")
        assert yes.exit_code == 0 and ran == ["host"], yes.output
        ran.clear()
    assert run(walls, ["config", "set", "apptainer.network", "host", "--global"]).exit_code == 0
    assert run(walls, ["claude", "update"]).exit_code == 0 and ran == ["host"]


@pytest.mark.parametrize("read", ["own", "list"])
@pytest.mark.parametrize("network", ["relay", "none", "host"])
def test_the_whole_network_for_the_installer_leaves_read_only_github_out(
        env: dict, monkeypatch: pytest.MonkeyPatch, read: str, network: str) -> None:
    """github.read is refused without the relay, and would refuse the one box that has the whole network."""
    from walls import ghread as G

    ran = []
    monkeypatch.setattr(P, "install_claude", lambda cfg: ran.append((cfg["apptainer"]["network"],
                                                                     G.enabled(cfg))) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(ran))
    run = CliRunner().invoke
    C.save_raw({"apptainer": {"network": network}, "github": {"read": read}})     # the command refuses it off the relay
    out = run(walls, ["claude", "install", "--with-network"], input="y\n")
    assert out.exit_code == 0 and ran == [("host", False)], out.output
    assert C.effective(C.load_raw(), None)["github"]["read"] == read          # for this one box only


@pytest.mark.parametrize("read", ["off", "own"])
def test_the_whole_network_for_the_installer_gets_no_github_token(
        env: dict, monkeypatch: pytest.MonkeyPatch, read: str) -> None:
    """What github.read keeps from a box stays out of the one box that runs without it."""
    ran = []
    monkeypatch.setattr(P, "install_claude", lambda cfg: ran.append(cfg["shell"]["env_pass"]) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(ran))
    C.save_raw({"apptainer": {"network": "relay"}, "github": {"read": read},
                "shell": {"env_pass": ["GH_TOKEN", "MY_NAME", "GIT_CONFIG_COUNT"]}})
    out = CliRunner().invoke(walls, ["claude", "install", "--with-network"], input="y\n")
    assert out.exit_code == 0 and "MY_NAME" in ran[0] and "TERM" in ran[0], out.output
    assert ("GH_TOKEN" in ran[0]) == ("GIT_CONFIG_COUNT" in ran[0]) == (read == "off")
    assert "GH_TOKEN" in C.effective(C.load_raw())["shell"]["env_pass"]       # for this one box only


SS = '''tcp   LISTEN 0 512 127.0.0.1:35001 0.0.0.0:* users:(("jupyter-lab",pid=11,fd=6))
tcp   LISTEN 0 128 0.0.0.0:22 0.0.0.0:*
tcp   LISTEN 0 128 [::1]:8787 [::]:* users:(("dask sched\\x1b[31m",pid=12,fd=6))
u_str LISTEN 0 128 @/tmp/.X11-unix/secret-name 123 * 0 users:(("Xvfb",pid=13,fd=3))
u_str LISTEN 0 128 /run/user/1/bus 124 * 0 users:(("dbus-daemon",pid=14,fd=3))
'''


def test_check_names_the_users_own_listeners(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan C13(c): what a box with the host's network can connect to."""
    assert P.own_listeners(lambda: SS) == [("jupyter-lab", "port 35001"), ("dask sched\\x1b[31m", "port 8787"),
                                           ("Xvfb", "an abstract socket")]
    cfg = C.effective({}, str(env["proj"]))
    monkeypatch.setattr(P, "own_listeners", lambda: P.__dict__["_listeners_for_test"])
    P._listeners_for_test = [("jupyter-lab", "port 35001"), ("dask sched\x1b[31m", "port 8787")]
    ok, line = (check := P._listener_check(cfg)).ok, check.line
    assert ok is None and "jupyter-lab (port 35001)" in line and "\x1b" not in line and "secret-name" not in line
    P._listeners_for_test = []
    assert P._listener_check(cfg)[0] is True
    P._listeners_for_test = None
    assert P._listener_check(cfg)[0] is None                     # never a failure
    cfg["apptainer"]["network"] = "none"
    assert "have none" in P._listener_check(cfg)[1]
    del P._listeners_for_test


def test_a_warning_for_path_folders_a_box_can_write(env: dict) -> None:
    """Plan C16: walls runs nothing from them, the user's own shell does."""
    tools = env["proj"] / "tools" / "bin"
    tools.mkdir(parents=True)
    made = launch(env, {}, {"PATH": f"{tools}:/usr/bin:{env['proj']}/x y/bin"})
    note = cli_module.writable_path_note(made.left_out)
    assert note and "2 folder(s)" in note and str(tools) in note and "your own shell does" in note
    assert cli_module.writable_path_note(launch(env, {}, {"PATH": "/usr/bin:/bin"}).left_out) is None
    many = [f"PATH entry /p/{n} is not used for host programs: a box can write there" for n in range(5)]
    assert "and 2 more" in cli_module.writable_path_note(many)
    assert cli_module.writable_path_note(["HTTPS_PROXY is not handed to the box: ..."]) is None
