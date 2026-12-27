"""No box without a session keyring of its own, unless a setting allows it (plan C24)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import broker as B
from walls import cli as cli_module
from walls import config as C
from walls import images as I
from walls import launch as L
from walls import provision as P
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A walls home, a folder to wall, and a host that refuses the keyring call."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    monkeypatch.setattr(L, "fresh_session_keyring", lambda: False)
    monkeypatch.setattr(L, "_keyring_done", None)
    monkeypatch.setattr(L, "_keyring_warned", False)
    assert CliRunner().invoke(walls, ["config", "set", "mounts.workdir", "/work"]).exit_code == 0
    return {"home": home, "proj": proj}


def allow() -> None:
    result = CliRunner().invoke(walls, ["config", "set", "launch.allow_shared_keyring", "true", "--global"])
    assert result.exit_code == 0, result.output


def test_the_setting_is_off_and_can_be_set_for_one_folder(env: dict) -> None:
    assert C.DEFAULTS["launch"]["allow_shared_keyring"] is False
    assert "launch.allow_shared_keyring" not in C.GLOBAL_ONLY_KEYS
    result = CliRunner().invoke(walls, ["config", "set", "launch.allow_shared_keyring", "true"])
    assert result.exit_code == 0, result.output
    raw = C.load_raw()
    assert C.effective(raw, Path.cwd())["launch"]["allow_shared_keyring"] is True      # this folder only
    assert C.effective(raw)["launch"]["allow_shared_keyring"] is False
    assert C.effective(raw, "/somewhere/else")["launch"]["allow_shared_keyring"] is False
    CliRunner().invoke(walls, ["config", "unset", "launch.allow_shared_keyring"])


def test_own_keyring_refuses_or_warns_once(env: dict, capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(L.LaunchError, match="launch.allow_shared_keyring"):
        L.own_keyring()
    assert L.own_keyring(allow_shared=True) is False and L.own_keyring(allow_shared=True) is False
    assert capsys.readouterr().err.count("warning") == 1


def test_a_keyring_of_our_own_is_fine(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "fresh_session_keyring", lambda: True)
    assert L.own_keyring() is True


def test_a_launch_is_refused_before_anything_is_started(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    started = []
    monkeypatch.setattr(L, "find_apptainer", lambda cfg, *a, **k: "/usr/bin/apptainer")       # also where there is none
    monkeypatch.setattr(cli_module, "execute", lambda *a, **k: started.append(a))
    result = CliRunner().invoke(walls, ["run", "--no-host-path", "--", "true"])
    assert result.exit_code != 0 and "session keyring of its own" in result.output and not started
    allow()
    monkeypatch.setattr(L, "_keyring_done", None)
    result = CliRunner().invoke(walls, ["run", "--no-host-path", "--", "true"])
    assert started, result.output


def test_a_dry_run_starts_nothing_and_is_not_refused(env: dict) -> None:
    result = CliRunner().invoke(walls, ["run", "--no-host-path", "--dry-run"])
    assert result.exit_code == 0 and "apptainer exec" in result.output


def test_prepare_refuses(env: dict) -> None:
    """The way `walls setup` and `walls claude install` start their box."""
    cfg = C.effective(C.load_raw(), env["proj"])
    launch = L.build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="",
                             environ={"HOME": str(env["home"]), "PATH": "/usr/bin"})
    assert launch.allow_shared_keyring is False
    with pytest.raises(L.LaunchError, match="session keyring of its own"):
        L.own_keyring(launch.allow_shared_keyring)


def test_image_pull_and_build_are_refused(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setattr(I, "run", lambda cmd: ran.append(cmd) or 0)
    cfg = C.effective(C.load_raw(), None)
    with pytest.raises(Exception, match="session keyring of its own"):
        cli_module._image_run(cfg, ["apptainer", "pull", "x.sif", "docker://x"])
    assert not ran
    cfg["launch"]["allow_shared_keyring"] = True
    assert cli_module._image_run(cfg, ["apptainer", "pull", "x.sif", "docker://x"]) == 0 and ran


def test_doctor_explains_and_runs_no_program_of_the_image(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    probed = []
    monkeypatch.setattr(P.G, "image_glibc", lambda image, apptainer, env=None: probed.append(apptainer))
    monkeypatch.setattr(B, "image_has_perl", lambda *a, **k: probed.append("perl") or True)
    result = CliRunner().invoke(walls, ["doctor"])
    line = [l for l in result.output.splitlines() if "session keyring" in l]
    assert line and line[0].startswith("  FAIL") and "launch.allow_shared_keyring true (for this folder" in line[0]
    assert "this folder can be walled" in result.output            # it went on
    assert all(p is None for p in probed)                            # no apptainer handed to a probe
    allow()
    result = CliRunner().invoke(walls, ["doctor"])
    line = [l for l in result.output.splitlines() if "session keyring" in l]
    assert line and line[0].startswith("  warn")


def _job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spec: dict) -> str:
    """A job folder whose start gets as far as the keyring call."""
    folder = tmp_path / "jobs" / "1"
    folder.mkdir(parents=True)
    (folder / "spec.json").write_text(json.dumps(spec))
    monkeypatch.setattr(B, "may_start", lambda spec_dir, environ: True)
    monkeypatch.setattr(B, "started_before", lambda spec_dir, environ: False)
    monkeypatch.setattr(B, "job_argv", lambda spec_dir, environ: (
        ["/usr/bin/apptainer", "--workdir", str(tmp_path / "scratch")], str(tmp_path / "vars"), ""))
    monkeypatch.setattr(B, "fresh_session_keyring", lambda: False)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return str(folder)


@pytest.mark.parametrize("spec", [{}, {"allow_shared_keyring": False}, {"allow_shared_keyring": "yes"}])
def test_a_job_does_not_run_without_a_keyring_of_its_own(tmp_path, monkeypatch, capsys, spec) -> None:
    ran = []
    monkeypatch.setattr(os, "execve", lambda *a: ran.append(a))
    with pytest.raises(SystemExit) as exit_:
        B.job_run(_job(tmp_path, monkeypatch, spec))
    assert exit_.value.code == 1 and not ran and "launch.allow_shared_keyring" in capsys.readouterr().err


def test_a_job_runs_when_the_spec_allows_it(tmp_path, monkeypatch, capsys) -> None:
    ran = []
    monkeypatch.setattr(os, "execve", lambda *a: ran.append(a))
    B.job_run(_job(tmp_path, monkeypatch, {"allow_shared_keyring": True}))
    assert ran and "warning" in capsys.readouterr().err


def test_the_setting_reaches_the_job_template() -> None:
    assert B.JobTemplate(argv=[], rcfile_text="", scaffold=None).allow_shared_keyring is False
    import inspect
    assert '"allow_shared_keyring": self.template.allow_shared_keyring' in inspect.getsource(B.Broker)
