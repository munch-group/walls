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
    assert C.DEFAULTS["apptainer"]["network"] == "host" and "apptainer.network" in C.GLOBAL_ONLY_KEYS
    run = CliRunner().invoke
    assert run(walls, ["config", "set", "apptainer.network", "none"]).exit_code != 0          # one folder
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
