"""``walls fetch --complete``: git in a box brings in what ``walls fetch`` wrote.

No box is started here: the script for it is run by bash in the folder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from .test_push import commit, env, git  # noqa: F401  (env is a fixture)
from walls import complete as F
from walls import config as C
from walls import hostenv
from walls import push as U
from walls.cli import walls
from walls.launch import LaunchError


@pytest.fixture
def theirs(env: dict, monkeypatch: pytest.MonkeyPatch) -> dict:  # noqa: F811
    """The push clone set up, a clone of somebody else's, and bash in place of the box."""
    U.setup(env["walled"], str(env["remote"]))
    env["other"] = env["tmp"] / "other"
    git(env["tmp"], "clone", "--quiet", str(env["remote"]), str(env["other"]))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setattr(F, "needs_job", lambda cfg: False)

    def in_box(cfg: dict, folder: str, file: str, branch: str, tip: str, identity: str = "") -> int:
        done = subprocess.run(F.command(file, branch, tip), cwd=folder, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        env["said"] = done.stdout
        return done.returncode

    monkeypatch.setattr(F, "in_box", in_box)
    return env


def fetch(env: dict, *args: str):  # noqa: F811
    return CliRunner().invoke(walls, ["fetch", "--complete", "--folder", str(env["walled"]), *args])


def theirs_pushed(env: dict, name: str, text: str = "x", branch: str = "main") -> str:  # noqa: F811
    tip = commit(env["other"], name, text)
    git(env["other"], "push", "--quiet", "origin", branch)
    return tip


def test_the_branch_checked_out_is_merged_and_the_file_removed(theirs: dict) -> None:
    walled = theirs["walled"]
    out = fetch(theirs)
    assert out.exit_code == 0 and "Nothing was written" in out.output and "said" not in theirs      # no box for nothing
    tip = theirs_pushed(theirs, "theirs")
    out = fetch(theirs)
    assert out.exit_code == 0, out.output + theirs["said"]
    assert git(walled, "rev-parse", "main") == tip and not (walled / U.BUNDLE).exists()
    assert "In the box" not in out.output and "git fetch" not in out.output
    commit(walled, "mine")                                            # both went on: a merge commit, without an editor
    tip = theirs_pushed(theirs, "theirs2")
    assert fetch(theirs, "main").exit_code == 0
    assert git(walled, "rev-parse", "main^2") == tip and (walled / "mine").is_file()


def test_another_branch_is_not_merged_into_the_one_checked_out(theirs: dict) -> None:
    walled = theirs["walled"]
    git(walled, "checkout", "--quiet", "-b", "work")
    before, tip = git(walled, "rev-parse", "HEAD"), theirs_pushed(theirs, "theirs")
    assert fetch(theirs, "main").exit_code == 0
    assert "Not merged: work is checked out, not main" in theirs["said"]
    assert git(walled, "rev-parse", "HEAD") == git(walled, "rev-parse", "main") == before
    assert git(walled, "rev-parse", "origin/main") == tip and not (walled / U.BUNDLE).exists()


def test_a_branch_the_folder_lacks_is_checked_out(theirs: dict) -> None:
    git(theirs["other"], "checkout", "--quiet", "-b", "feature")
    tip = theirs_pushed(theirs, "new", branch="feature")
    assert fetch(theirs, "feature").exit_code == 0, theirs["said"]
    assert git(theirs["walled"], "symbolic-ref", "--short", "HEAD") == "feature"
    assert git(theirs["walled"], "rev-parse", "HEAD") == tip


def test_all_branches_are_brought_in_and_none_merged(theirs: dict) -> None:
    walled, before = theirs["walled"], theirs["first"]
    tip = theirs_pushed(theirs, "theirs")
    out = fetch(theirs, "--all")
    assert out.exit_code == 0 and "Merge what you need" in theirs["said"] and "In the box" not in out.output
    assert git(walled, "rev-parse", "main") == before and git(walled, "rev-parse", "origin/main") == tip
    assert not (walled / U.BUNDLE).exists()


def test_a_conflict_and_changes_in_the_way_are_said(theirs: dict) -> None:
    walled = theirs["walled"]
    theirs_pushed(theirs, "README", "theirs")
    (walled / "README").write_text("not committed")
    out = fetch(theirs)
    assert out.exit_code == 1 and "Not merged. The commits are here as origin/main." in theirs["said"]
    assert (walled / "README").read_text() == "not committed"
    commit(walled, "README", "mine")
    out = fetch(theirs)
    assert out.exit_code == 1 and "stopped at conflicts" in theirs["said"] and "git merge --abort" in theirs["said"]
    git(walled, "merge", "--abort")
    assert (walled / "README").read_text() == "mine"


def test_an_older_file_is_not_taken_for_the_one_just_written(theirs: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    theirs_pushed(theirs, "theirs")
    U.fetch(theirs["walled"])
    script = F.SCRIPT.replace("-gt 60", "-gt 0")
    done = subprocess.run(["bash", "-c", script, "walls-fetch", U.BUNDLE, "main", "0" * 40], cwd=theirs["walled"],
                          capture_output=True, text=True)
    assert done.returncode == 1 and "not the one just written" in done.stderr
    assert git(theirs["walled"], "rev-parse", "main") == theirs["first"]


def test_a_box_that_does_not_start_leaves_the_file_and_says_so(theirs: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*args: object) -> int:
        raise LaunchError("no image")

    theirs_pushed(theirs, "theirs")
    monkeypatch.setattr(F, "in_box", refused)
    out = fetch(theirs)
    assert out.exit_code == 1 and "no image" in out.output and "without --complete prints" in " ".join(out.output.split())
    assert (theirs["walled"] / U.BUNDLE).is_file()


def test_the_box_has_no_network_no_github_and_no_slurm(tmp_path: Path) -> None:
    cfg = C.effective({"apptainer": {"network": "relay"}, "slurm": {"enabled": True},
                       "github": {"read": "own", "login": "alice"},
                       "shell": {"env_pass": ["GH_TOKEN", "EDITOR"]}}, str(tmp_path))
    now = F.settings(cfg)
    assert now["apptainer"]["network"] == "none" and now["github"]["read"] == "off" and not now["slurm"]["enabled"]
    assert "GH_TOKEN" not in now["shell"]["env_pass"] and "EDITOR" in now["shell"]["env_pass"]
    assert cfg["apptainer"]["network"] == "relay" and cfg["github"]["read"] == "own"        # the folder's are as before


def test_a_host_that_starts_no_box_does_it_in_a_job(theirs: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    tip = theirs_pushed(theirs, "theirs")
    ran: list = []
    monkeypatch.setattr(F, "needs_job", lambda cfg: True)
    monkeypatch.setattr(hostenv, "find", lambda name, also=(), environ=None: f"/usr/bin/{name}")
    real = subprocess.run
    monkeypatch.setattr(F.subprocess, "run", lambda argv, **kw: ran.append(argv) or subprocess.CompletedProcess(argv, 0)
                        if argv[0] == "/usr/bin/srun" else real(argv, **kw))
    out = fetch(theirs)
    assert out.exit_code == 0 and "in a short Slurm job" in out.output, out.output
    assert ran[0][:1] == ["/usr/bin/srun"] and ran[0][ran[0].index("fetch-complete"):] == [
        "fetch-complete", "--folder", str(theirs["walled"]), "--branch", "main", "--tip", tip]
    assert "said" not in theirs
    # what the job runs is this walls: it knows the command
    start = ran[0][1 + len(F.JOB):]
    helped = real([*start[:start.index("fetch-complete") + 1], "--help"], capture_output=True, text=True, cwd="/")
    assert helped.returncode == 0 and "--tip" in helped.stdout


def test_when_a_job_is_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = C.effective({}, None)
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    monkeypatch.setattr(F.shutil, "which", lambda name: "/usr/bin/srun")
    monkeypatch.setattr(F, "private_pid_supported", lambda: False)
    assert F.needs_job(cfg)
    assert not F.needs_job(C.merge(cfg, {"apptainer": {"private_pid": False}}))
    monkeypatch.setenv("SLURM_JOB_ID", "7")
    assert not F.needs_job(cfg)
    monkeypatch.delenv("SLURM_JOB_ID")
    monkeypatch.setattr(F, "private_pid_supported", lambda: None)
    assert not F.needs_job(cfg)


def test_the_box_is_one_of_the_folder_s_own(theirs: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    tools, ran = theirs["tmp"] / "tools", []
    tools.mkdir()
    (tools / "apptainer").write_text("#!/bin/sh\n")
    (tools / "apptainer").chmod(0o755)
    monkeypatch.setenv("HOME", str(theirs["tmp"] / "home"))
    monkeypatch.setenv("WALLS_HOME", str(theirs["tmp"] / "wallshome"))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setattr(F, "prepare", lambda launch: ran.append(launch))
    monkeypatch.setattr(F, "supervise", lambda argv, env: ran.append(argv) or 3)
    cfg = C.effective({"apptainer": {"network": "relay"}, "mounts": {"workdir": "/work"},
                       "shell": {"prompt": "walls", "import_color_aliases": False}}, str(theirs["walled"]))
    assert F.in_box(cfg, str(theirs["walled"]), U.BUNDLE, "main", "a" * 40, "") == 3
    launch, argv = ran
    assert argv[argv.index("--network") + 1] == "none" and launch.network == "none"
    assert argv[-4:] == ["walls-fetch", U.BUNDLE, "main", "a" * 40]
    assert str(launch.cwd) == str(theirs["walled"])


def test_the_job_runs_in_the_root_folder_and_finds_the_programs_of_the_host(theirs: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """The folder walls runs in counts as one a box can write; ``/``, where the job runs, is never given to a box."""
    from walls import launch as L

    tools = theirs["tmp"] / "tools"
    tools.mkdir()
    (tools / "apptainer").write_text("#!/bin/sh\n")
    (tools / "apptainer").chmod(0o755)
    monkeypatch.setenv("WALLS_HOME", str(theirs["tmp"] / "wallshome"))
    monkeypatch.setenv("PATH", str(tools))
    cfg = C.effective({}, str(theirs["walled"]))
    monkeypatch.chdir("/")
    assert L.find_apptainer(cfg, [theirs["walled"]]) == hostenv.find("apptainer") == str(tools / "apptainer")
    monkeypatch.chdir(tools)                                            # any other folder counts as before
    with pytest.raises(LaunchError, match="a folder a box can write"):
        L.find_apptainer(cfg)
    with pytest.raises(hostenv.HostProgramError):
        hostenv.find("apptainer")
