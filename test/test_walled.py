"""Tests for the record of what boxes can write (walls.walled)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import walled as W
from walls.cli import walls
from walls.launch import LaunchError, build_command, find_apptainer, prepare


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An isolated HOME, and so an isolated ~/.walls with an empty record."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("WALLS_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
    return Path(os.path.realpath(home))


def _folder(tmp_path, name):
    p = tmp_path / name
    p.mkdir(parents=True)
    return Path(os.path.realpath(p))


def _launch(cwd, home, **kw):
    raw = {"mounts": {"workdir": "/work"}}
    return build_command(C.effective(raw), cwd, apptainer="apptainer", user="u", aliases=[],
                         host_prompt="$ ", environ={"HOME": str(home), "PATH": "/usr/bin"}, **kw)


def _startable(launch):
    """Let `prepare` get as far as the record: an image file, no test of the host."""
    launch.image.parent.mkdir(parents=True, exist_ok=True)
    launch.image.write_text("")
    launch.private_pid = False


def test_add_entries_and_drop(home, tmp_path):
    a = _folder(tmp_path, "a")
    assert W.entries() == []
    assert W.add(a, "folder")
    assert W.add(a, "folder")                       # twice is one entry
    assert W.entries() == [W.Entry(str(a), "folder")]
    assert W.drop(a) is True
    assert W.entries() == []
    assert W.add(a, "folder") is False              # seeding does not bring it back
    assert W.entries() == []
    assert W.add(a, "folder", again=True)           # walling it again does
    assert W.entries() == [W.Entry(str(a), "folder")]
    assert W.drop(tmp_path / "never") is False


def test_the_real_path_is_recorded(home, tmp_path):
    a = _folder(tmp_path, "a")
    (tmp_path / "link").symlink_to(a)
    W.add(tmp_path / "link", "folder")
    assert [e.path for e in W.entries()] == [str(a)]


def test_entries_made_at_the_same_time_are_all_kept(home, tmp_path):
    folders = [_folder(tmp_path, f"f{i}") for i in range(40)]
    threads = [threading.Thread(target=W.add, args=(f, "folder")) for f in folders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [e.path for e in W.entries()] == sorted(map(str, folders))


def test_a_launch_records_what_it_lets_the_box_write(home, tmp_path):
    a, data, ref = _folder(tmp_path, "a"), _folder(tmp_path, "data"), _folder(tmp_path, "ref")
    launch = _launch(a, home, extra_rw=[str(data)], extra_ro=[str(ref)])
    assert W.entries() == []                        # building records nothing
    _startable(launch)
    prepare(launch)
    kinds = {e.path: e.kind for e in W.entries()}
    assert kinds[str(a)] == "folder" and kinds[str(data)] == "rw"
    assert str(ref) not in kinds
    assert kinds[str(home / ".walls" / "home")] == "home"
    assert kinds[str(home / ".walls" / "work")] == "work"


def test_no_launch_when_the_record_cannot_be_written(home, tmp_path):
    a = _folder(tmp_path, "a")
    launch = _launch(a, home)
    _startable(launch)
    record = home / ".walls" / "walled"
    record.chmod(0o500)
    try:
        with pytest.raises(LaunchError, match="record"):
            prepare(launch)
    finally:
        record.chmod(0o700)


def test_seeding_reads_what_earlier_versions_left(home, tmp_path):
    cfg_folder, cfg_rw, job_folder, job_rw, counted, pushed = (
        _folder(tmp_path, n) for n in ("cfg", "cfgrw", "job", "jobrw", "counted", "pushed"))
    raw = {"folders": {str(cfg_folder): {"mounts": {"rw": [str(cfg_rw)]}}}}
    ledger = home / ".walls" / "slurm"
    (ledger / "jobs" / "7").mkdir(parents=True)
    (ledger / "jobs" / "7" / "spec.json").write_text(json.dumps({
        "box_folder": str(job_folder),
        "argv": ["apptainer", "exec", "--bind", f"{job_rw}:{job_rw}:rw",
                 "--bind", "/usr/local:/usr/local:ro", "img.sif"]}))
    (ledger / "jobs" / "8").mkdir()
    (ledger / "jobs" / "8" / "spec.json").write_text("not json")
    (ledger / "submissions.json").write_text(json.dumps({"folders": {str(counted): 3}}))
    clone = home / ".walls" / "push" / "x.git"
    clone.mkdir(parents=True)
    (clone / "config").write_text(f"[core]\n\tbare = true\n[walls]\n\tsource = {pushed}\n")
    (home / "claude-home").mkdir()

    assert W.seed(raw) == 7
    kinds = {e.path: e.kind for e in W.entries()}
    assert kinds == {str(cfg_folder): "folder", str(cfg_rw): "rw", str(job_folder): "folder",
                     str(job_rw): "rw", str(counted): "folder", str(pushed): "folder",
                     str(home / "claude-home"): "home"}
    W.drop(counted)
    assert W.seed(raw) == 0                         # once only
    assert str(counted) not in {e.path for e in W.entries()}


def test_a_folder_known_only_by_its_scratch_folder_is_found(home, tmp_path):
    """walls 0.3.4 and earlier left nothing of a walled folder but its scratch folder."""
    b = _folder(tmp_path, "b")
    (b / "env" / "bin").mkdir(parents=True)
    work = home / ".walls" / "work"
    (work / W.scratch_name(b)).mkdir(parents=True)
    cfg = C.effective({})
    assert W.writable_place(tmp_path / "elsewhere", cfg) is None
    assert W.writable_place(b / "env" / "bin" / "git", cfg) == str(b)
    assert W.entries() == [W.Entry(str(b), "folder")]   # and it is in the record now
    W.drop(b)
    assert W.writable_place(b / "env" / "bin" / "git", cfg) is None


def test_the_outermost_walled_folder_is_named(home, tmp_path):
    outer = _folder(tmp_path, "outer")
    inner = outer / "people" / "me"
    inner.mkdir(parents=True)
    work = home / ".walls" / "work"
    for f in (outer, inner):
        (work / W.scratch_name(f)).mkdir(parents=True)
    assert W.writable_place(inner / "x", C.effective({})) == str(outer)


def test_steps_names_every_path_on_the_way(home, tmp_path):
    b = _folder(tmp_path, "b")
    secret = _folder(tmp_path, "secret")
    own = _folder(tmp_path, "own")
    (b / "env").symlink_to(secret)                  # made by a box
    (own / "proj").symlink_to(b)                    # the user's own link, outside every such place
    got = W.steps(own / "proj" / "env" / "bin")
    assert got[0] == str(own / "proj" / "env" / "bin")
    assert str(b / "env" / "bin") in got            # the step in between
    assert got[-1] == str(secret / "bin")
    W.add(b, "folder")
    # as given and as resolved, the path is outside b; on the way it is not
    assert W.writable_place(own / "proj" / "env" / "bin", C.effective({})) == str(b)


def test_steps_ends_on_a_link_that_leads_to_itself(home, tmp_path):
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    assert W.steps(tmp_path / "loop" / "x")[0] == str(tmp_path / "loop" / "x")


def test_a_program_in_another_walled_folder_is_passed_over(home, tmp_path, monkeypatch):
    """What a box of folder B planted is not run by a launch in folder A."""
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    good = _folder(tmp_path, "sys")
    for d in (b / "env" / "bin", good):
        d.mkdir(parents=True, exist_ok=True)
        (d / "apptainer").write_text("#!/bin/sh\n")
        (d / "apptainer").chmod(0o755)
    monkeypatch.setenv("PATH", f"{b / 'env' / 'bin'}:{good}")
    monkeypatch.chdir(a)
    cfg = C.effective({})
    assert find_apptainer(cfg, [a]) == str(b / "env" / "bin" / "apptainer")   # b is not known
    W.add(b, "folder")
    assert find_apptainer(cfg, [a]) == str(good / "apptainer")
    # also when PATH reaches it through a link of the user's own
    (tmp_path / "mine").symlink_to(b / "env" / "bin")
    monkeypatch.setenv("PATH", f"{tmp_path / 'mine'}:{good}")
    assert find_apptainer(cfg, [a]) == str(good / "apptainer")


def test_config_walled_lists_and_drops(home, tmp_path):
    a = _folder(tmp_path, "a")
    runner = CliRunner()
    assert "nothing recorded" in runner.invoke(walls, ["config", "walled"]).output
    W.add(a, "folder")
    W.add(tmp_path / "gone", "rw")
    out = runner.invoke(walls, ["config", "walled"]).output
    assert f"walled folder     {a}" in out
    assert "read-write mount" in out and "(missing)" in out
    res = runner.invoke(walls, ["config", "walled", "--drop", str(a)])
    assert res.exit_code == 0 and "dropped" in res.output
    assert str(a) not in runner.invoke(walls, ["config", "walled"]).output
    assert "was not in the record" in runner.invoke(walls, ["config", "walled", "--drop", str(a)]).output


@pytest.mark.parametrize("args", [
    ["--bind", "/etc:/etc"], ["-B", "/etc"], ["--bind=/etc"], ["--mount", "type=bind,src=/etc,dst=/x"],
    ["--overlay", "x.img"], ["--home", "/tmp/h"], ["-H", "/tmp/h"], ["--workdir", "/tmp"],
    ["--scratch", "/x"], ["--fusemount", "host:x /y"], ["-cB", "/etc"], ["--writable"],
    ["--env-file", "f"], ["--no-home"], ["--fakeroot"], ["--hostname"], ["--nv=1"],
])
def test_extra_args_that_are_not_allowed(home, tmp_path, args):
    with pytest.raises(C.ConfigError, match="apptainer.extra_args"):
        C.check_extra_args(args)
    with pytest.raises(LaunchError, match="apptainer.extra_args"):
        build_command(C.effective({"apptainer": {"extra_args": args}, "mounts": {"workdir": "/work"}}),
                      _folder(tmp_path, "a"), apptainer="apptainer", user="u", aliases=[],
                      host_prompt="$ ", environ={"HOME": str(home), "PATH": "/usr/bin"})


def test_extra_args_that_are_allowed(home, tmp_path):
    args = ["--nv", "--hostname", "box", "--memory=4G", "--no-eval"]
    C.check_extra_args(args)
    launch = build_command(C.effective({"apptainer": {"extra_args": args}, "mounts": {"workdir": "/work"}}),
                           _folder(tmp_path, "a"), apptainer="apptainer", user="u", aliases=[],
                           host_prompt="$ ", environ={"HOME": str(home), "PATH": "/usr/bin"})
    assert launch.argv[launch.argv.index("--nv"):][:5] == args


def test_extra_args_are_checked_when_set(home):
    runner = CliRunner()
    res = runner.invoke(walls, ["config", "set", "apptainer.extra_args", "--", "--bind", "/etc"])
    assert res.exit_code != 0 and "not allowed" in res.output
    assert runner.invoke(walls, ["config", "set", "apptainer.extra_args", "--", "--nv"]).exit_code == 0
