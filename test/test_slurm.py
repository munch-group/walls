"""Tests for Slurm access from a box: the policy, the broker and the job runner."""

from __future__ import annotations

import base64
import dataclasses
import errno
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import broker as B
from walls import config as C
from walls import shim
from walls import slurm as S
from walls.cli import walls
from walls.launch import LaunchError, build_command, check_writable

SCRIPT = "#!/bin/bash\necho hi\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An isolated HOME and walls folder, and a project folder to wall in."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return {"home": Path(os.path.realpath(home)), "proj": Path(os.path.realpath(proj)),
            "tmp": Path(os.path.realpath(tmp_path))}


# --------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text,minutes", [
    ("30", 30), ("90:30", 91), ("1:30:00", 90), ("1-12", 2160), ("1-0:30", 1470),
    ("0-00:00:01", 1), ("00:15:00", 15),
])
def test_parse_time(text, minutes):
    assert S.parse_time(text) == minutes


@pytest.mark.parametrize("text", ["0", "00:00:00", "UNLIMITED", "INFINITE", "-5", "1h", "", "1:2:3:4", "1.5"])
def test_parse_time_refuses(text):
    with pytest.raises(S.PolicyError):
        S.parse_time(text)


@pytest.mark.parametrize("text,mb", [("800", 800), ("800M", 800), ("4G", 4096), ("4g", 4096),
                                     ("1T", 1048576), ("2048K", 2), ("1GB", 1024)])
def test_parse_mem(text, mb):
    assert S.parse_mem(text) == mb


@pytest.mark.parametrize("text", ["0", "0G", "1.5G", "-1", "all", "", "4X"])
def test_parse_mem_refuses(text):
    with pytest.raises(S.PolicyError):
        S.parse_mem(text)


@pytest.mark.parametrize("text,count", [("0-3", 4), ("5", 1), ("1,3,5-9", 7), ("0-15:4", 4),
                                        ("0-15%4", 16), ("1,1,2", 2)])
def test_parse_array(text, count):
    assert S.parse_array(text) == count


@pytest.mark.parametrize("text", ["", "3-1", "0-3%0", "a", "0-3%2%2", "0-99999999", "1;2", "0-3:0"])
def test_parse_array_refuses(text):
    with pytest.raises(S.PolicyError):
        S.parse_array(text)


def test_patterns():
    S.check_pattern("logs/%x-%A_%4a.%j.out")
    S.check_pattern("100%%")
    for bad in ("%s.out", "x%", "%t", "%999a"):
        with pytest.raises(S.PolicyError):
            S.check_pattern(bad)
    kw = dict(job_id="77", array_job_id="70", array_task_id="3", job_name="n", user="u", node="cn1")
    assert S.expand_pattern("%x-%A_%4a-%j-%u-%N-%%", **kw) == "n-70_0003-77-u-cn1-%"
    kw.update(array_job_id=None, array_task_id=None)
    assert S.expand_pattern("%A_%a", **kw) == f"77_{S.NO_ARRAY_TASK}"


# --------------------------------------------------------------------------
# Option parsing
# --------------------------------------------------------------------------

def test_parse_options_forms():
    opts, ignored, pos, first = S.parse_options(
        "sbatch", ["-c4", "-n", "2", "--time=10", "--mem", "1G", "-Qv", "--mail-type=ALL", "job.sh", "-x", "a"],
        S.SBATCH, stop_at_positional=True)
    assert opts == [("cpus-per-task", "4"), ("ntasks", "2"), ("time", "10"), ("mem", "1024M")]
    assert ignored == ["--mail-type"]
    assert pos == ["job.sh", "-x", "a"] and first == 8


@pytest.mark.parametrize("args", [
    ["--tim=10"],                      # abbreviations are not accepted
    ["--uid=0"], ["--gres=gpu:1"], ["--qos=x"], ["--exclusive"], ["--nodelist=a"],
    ["--container=x"], ["--bcast=/x"], ["--propagate"], ["--begin=now"], ["--hold"], ["-H"],
    ["--signal=B:USR1"], ["--requeue"], ["--reservation=r"], ["-M", "c"], ["--prolog=x"],
    ["--time"],                        # missing value
    ["--parsable=1"],                  # value where none is taken
    ["--job-name=a b"], ["--job-name=$(id)"], ["--job-name=a\nb"],
    ["--time=0"], ["--time=UNLIMITED"], ["--mem=0"], ["--nodes=2"], ["-N", "1-4"],
    ["--constraint=a*2"], ["--dependency=expand:1"], ["--dependency=singleton"],
    ["--dependency=afterok:1?afterok:2"], ["--output=%s"], ["--open-mode=x"],
    ["--partition=a b"], ["--account=x;y"], ["--array=0-3%0"], ["--cpus-per-task=0"],
])
def test_sbatch_refuses(args):
    with pytest.raises(S.PolicyError):
        cmd = S.parse_sbatch([*args, "--wrap", "true"])
        S.plan_sbatch(cmd, None, S.Limits(max_cpus=64, max_time=10 ** 6, max_mem=10 ** 9, max_array=10 ** 4,
                                          partitions=("p",), account="acc"))


def test_sbatch_sources():
    assert S.parse_sbatch(["--wrap", "echo hi"]).source == "wrap"
    assert S.parse_sbatch(["-c", "1"]).source == "stdin"
    cmd = S.parse_sbatch(["-J", "x", "job.sh", "a", "--b"])
    assert (cmd.source, cmd.script_index, cmd.script_path, cmd.script_args) == ("file", 2, "job.sh", ["a", "--b"])
    with pytest.raises(S.PolicyError):
        S.parse_sbatch(["--wrap", "x", "job.sh"])


def test_sbatch_plan_defaults_are_explicit():
    plan = S.plan_sbatch(S.parse_sbatch(["dir/job.sh"]), SCRIPT, S.Limits(account="acc"))
    assert plan.options == ["--time=15", "--ntasks=1", "--cpus-per-task=1", "--mem=1024M", "--account=acc"]
    assert (plan.job_name, plan.output, plan.error, plan.input) == ("job.sh", "slurm-%j.out", "slurm-%j.out", "/dev/null")
    assert plan.njobs == 1 and not plan.append and plan.chdir is None


def test_sbatch_directives_and_precedence():
    script = ("#!/bin/bash\n# a comment\n\n#SBATCH --time=5 -c 2   # two cores\n#SBATCH --job-name=fromscript\n"
              "#SBATCH --mail-user=a@b\n#SBATCHX --time=99\necho run\n#SBATCH --time=99\n")
    limits = S.Limits(max_cpus=4, max_time=60)
    plan = S.plan_sbatch(S.parse_sbatch(["--job-name=cli", "job.sh"]), script, limits)
    assert "--time=5" in plan.options and "--cpus-per-task=2" in plan.options
    assert plan.job_name == "cli"
    assert any("--mail-user" in w for w in plan.warnings)
    assert not any("error:" in w for w in plan.warnings)   # gwf treats "error:" as a failure
    with pytest.raises(S.PolicyError):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), "#!/bin/bash\n#SBATCH --uid=0\n", limits)
    with pytest.raises(S.PolicyError):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), "#!/bin/bash\n#SBATCH --wrap=x\n", limits)


@pytest.mark.parametrize("args,key", [
    (["--time=16"], "max_time"), (["-c", "2"], "max_cpus"), (["-n", "2"], "max_cpus"),
    (["--mem=2G"], "max_mem"), (["--mem-per-cpu=2G"], "max_mem"), (["--array=0-4"], "max_array"),
])
def test_sbatch_limits(args, key):
    with pytest.raises(S.PolicyError, match=f"slurm.{key}"):
        S.plan_sbatch(S.parse_sbatch([*args, "--wrap", "true"]), None, S.Limits())
    # exactly at the limit is fine
    at = {"max_time": ["--time=15"], "max_cpus": ["-c", "1"], "max_mem": ["--mem=1G"], "max_array": ["--array=0-3"]}[key]
    S.plan_sbatch(S.parse_sbatch([*at, "--wrap", "true"]), None, S.Limits())


def test_sbatch_partition_and_account():
    limits = S.Limits(partitions=("short", "normal"), account="proj")
    plan = S.plan_sbatch(S.parse_sbatch(["-p", "short,normal", "-A", "proj", "--wrap", "x"]), None, limits)
    assert "--partition=short,normal" in plan.options and "--account=proj" in plan.options
    for bad in (["-p", "gpu"], ["-A", "other"]):
        with pytest.raises(S.PolicyError):
            S.plan_sbatch(S.parse_sbatch([*bad, "--wrap", "x"]), None, limits)
    with pytest.raises(S.PolicyError):
        S.plan_sbatch(S.parse_sbatch(["-p", "short", "--wrap", "x"]), None, S.Limits())


def test_the_account_in_the_environment_of_a_box_does_not_choose_the_account_of_a_job(monkeypatch):
    """SLURM_ACCOUNT is handed to a box (shell.env_pass): it is a name to read, nothing Slurm is run with."""
    from walls import broker as B

    monkeypatch.setenv("SLURM_ACCOUNT", "other")
    monkeypatch.setenv("SBATCH_ACCOUNT", "other")
    assert not any(name.endswith("_ACCOUNT") for name in B.clean_env())       # what real Slurm commands are run with
    box = [("SLURM_ACCOUNT", "other"), ("SBATCH_ACCOUNT", "other"), ("KEEP", "1")]
    assert S.job_environment(None, box) == [("KEEP", "1")]                    # and not carried into the job
    plan = S.plan_sbatch(S.parse_sbatch(["--wrap", "x"]), None, S.Limits(account="proj"))
    assert "--account=proj" in plan.options and not any("other" in o for o in plan.options)
    assert not any("account" in o for o in S.plan_sbatch(S.parse_sbatch(["--wrap", "x"]), None, S.Limits()).options)


@pytest.mark.parametrize("script", ["", "echo no shebang\n", "#!/bin/sh\r\necho x\r\n", "#!/bin/sh\n\0"])
def test_sbatch_script_checks(script):
    with pytest.raises(S.PolicyError):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), script, S.Limits())


def test_gwf_submission():
    """The command line and script gwf's Slurm backend produces."""
    script = ("#!/proj/.pixi/envs/default/bin/python -mgwf.exec\n#SBATCH --job-name=align_1\n#SBATCH -c 1\n"
              "#SBATCH --mem=1g\n#SBATCH -t 00:10:00\n#SBATCH -A proj\n#SBATCH --mail-type=FAIL\n"
              "#SBATCH --output=/proj/.gwf/logs/align_1.stdout\n#SBATCH --error=/proj/.gwf/logs/align_1.stderr\n"
              "\n#GWF TARGET align_1\n")
    cmd = S.parse_sbatch(["--parsable", "--dependency=afterok:101:102"])
    plan = S.plan_sbatch(cmd, script, S.Limits(account="proj"))
    assert plan.parsable and plan.dependencies == ["101", "102"]
    assert (plan.output, plan.error) == ("/proj/.gwf/logs/align_1.stdout", "/proj/.gwf/logs/align_1.stderr")
    assert S.plan_query("squeue", ["--noheader", "--format=%i;%t", "--all"], "u") == \
        ["--me", "--noheader", "--format=%i;%t", "--all"]
    assert S.plan_query("sacct", ["--noheader", "--parsable2", "--format=jobid,state", "--allocations",
                                  "--jobs", "101,102"], "u") == \
        ["--user=u", "--noheader", "--parsable2", "--format=jobid,state", "--allocations", "--jobs=101,102"]
    assert S.plan_scancel(["--verbose", "101"]) == (["--verbose"], ["101"])


@pytest.mark.parametrize("cmd,args", [
    ("squeue", ["-u", "someoneelse"]), ("squeue", ["--iterate=5"]), ("squeue", ["-i", "5"]),
    ("squeue", ["-M", "all"]), ("squeue", ["extra"]), ("squeue", ["-j", "1;id"]),
    ("sacct", ["--file=/etc/passwd"]), ("sacct", ["-f", "/x"]), ("sacct", ["-a"]),
    ("sacct", ["--allusers"]), ("sacct", ["-u", "root"]), ("sacct", ["--format=a b"]),
    ("sinfo", ["--iterate=1"]), ("sinfo", ["-M", "x"]),
])
def test_queries_refuse(cmd, args):
    with pytest.raises(S.PolicyError):
        S.plan_query(cmd, args, "me")


def test_queries_keep_own_user():
    assert S.plan_query("squeue", ["-u", "me", "--me", "-h"], "me") == ["--me", "--noheader"]
    assert S.plan_query("sacct", ["-u", "me", "-X"], "me") == ["--user=me", "--allocations"]


@pytest.mark.parametrize("args", [[], ["-u", "me"], ["--name=x"], ["-p", "short"], ["1;2"], ["--signal=SEGV", "1"],
                                  ["abc"]])
def test_scancel_refuses(args):
    with pytest.raises(S.PolicyError):
        S.plan_scancel(args)


def test_job_environment():
    client = [("A", "1"), ("B", "two words"), ("PWD", "/x"), ("SLURM_JOB_ID", "9"), ("bad-name", "x"),
              ("BASH_FUNC_f%%", "() { :; }"), ("TMPDIR", "/t")]
    assert S.job_environment(None, client) == [("A", "1"), ("B", "two words")]
    assert S.job_environment("ALL,C=3", client) == [("A", "1"), ("B", "two words"), ("C", "3")]
    assert S.job_environment("B,C=3,MISSING", client) == [("B", "two words"), ("C", "3")]
    assert S.job_environment("NONE", client) == [] and S.job_environment("NIL", client) == []
    with pytest.raises(S.PolicyError):
        S.job_environment("A;B=1", client)
    text = S.render_env_file([("X", "a'b $(id) `id`\nnext")])
    out = subprocess.run(["bash", "-c", f"{text}printf %s \"$X\""], capture_output=True, text=True).stdout
    assert out == "a'b $(id) `id`\nnext"


def test_parse_jobs():
    jobs = S.parse_jobs("10|RUNNING|walls:3\n11_2|PENDING|(null)\n12_[0-9%2]|PENDING|walls:4\n\n13|PENDING|a|b\n")
    assert [(j.job_id, j.tasks, j.from_box) for j in jobs] == [
        ("10", 1, True), ("11", 1, False), ("12", 10, True), ("13", 1, False)]
    for bad in ("garbage", "x|RUNNING|c", "1_[a]|PENDING|c"):
        with pytest.raises(S.PolicyError):
            S.parse_jobs(bad)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def test_config_slurm_keys(env):
    raw: C.Config = {}
    assert C.parse_value("slurm.max_jobs", ["12"]) == 12
    for key, bad in (("slurm.max_jobs", "many"), ("slurm.max_jobs", "-1"), ("slurm.max_time", "0"),
                     ("slurm.max_mem", "lots"), ("slurm.account", "a b")):
        with pytest.raises(C.ConfigError):
            C.parse_value(key, [bad])
    C.set_value(raw, "slurm.max_jobs", 12, None)
    C.set_value(raw, "slurm.partitions", ["short", "normal"], None)
    C.set_value(raw, "slurm.partitions", ["short"], str(env["proj"]))
    C.save_raw(raw)
    assert C.effective(C.load_raw())["slurm"]["partitions"] == ["short", "normal"]
    eff = C.effective(C.load_raw(), env["proj"])
    assert eff["slurm"]["partitions"] == ["short"]          # replaced, not added to
    assert eff["slurm"]["max_jobs"] == 12 and eff["slurm"]["enabled"] is False
    with pytest.raises(C.ConfigError):
        C.validate_table({"slurm": {"max_jobs": True}}, "x")
    with pytest.raises(C.ConfigError):
        C.validate_table({"slurm": {"max_time": "UNLIMITED"}}, "x")
    with pytest.raises(C.ConfigError):
        C.set_value({}, "slurm.bin_dir", "/opt/slurm/bin", str(env["proj"]))


@pytest.mark.parametrize("bad", ["a,b", "a=b", "a b", "a\nb", "", "x" * 129])
def test_config_partition_names(bad):
    """Partition names must be plain names: they are joined with commas for a box."""
    assert C.parse_value("slurm.partitions", ["short", "normal-2"]) == ["short", "normal-2"]
    with pytest.raises(C.ConfigError, match="partition"):
        C.parse_value("slurm.partitions", ["short", bad])
    with pytest.raises(C.ConfigError, match="partition"):
        C.validate_table({"slurm": {"partitions": ["short", bad]}}, "x")
    with pytest.raises(C.ConfigError, match="partition"):
        C.validate_table({"folders": {"/p": {"slurm": {"partitions": [bad]}}}}, "x")


# --------------------------------------------------------------------------
# Broker
# --------------------------------------------------------------------------

class FakeSlurm:
    """Stands in for the Slurm commands: records what is run."""

    def __init__(self):
        self.calls = []
        self.queue = ""
        self.next_id = 500
        self.readback = "15:00|1|1|1G"
        self.squeue_fails = False
        self.root = None          # the ledger whose jobs/N the listed jobs run in
        self.elsewhere = set()    # ids of jobs with a walls comment that are of another ledger
        self.json_hides = set()   # ids that squeue --json leaves out (ended since they were listed)
        self.states = []          # answers to 'squeue --format=%T', one per call; then empty
        self.sacct = ""
        self.scontrol = ""
        self.priority = 0             # answer to 'squeue --format=%F|%Q': 0 is a held job

    def __call__(self, argv):
        self.calls.append(argv)
        tool = os.path.basename(argv[0])
        if tool == "squeue" and "--json" in argv:
            # the working folders: a job with a walls comment is of the ledger `root`, unless in `elsewhere`
            asked = next(a for a in argv if a.startswith("--jobs=")).split("=", 1)[1].split(",")
            jobs = []
            for line in self.queue.splitlines():
                raw, _state, comment = line.split("|", 2)
                base = raw.split("_")[0].split("+")[0]
                if base in asked and base not in self.json_hides:
                    folder = ("/somewhere/else" if base in self.elsewhere else
                              f"{self.root}/jobs/{comment.split(':', 1)[1]}")
                    jobs.append({"job_id": int(base), "array_job_id": {"set": True, "number": 0},
                                 "current_working_directory": folder})
            return 0, json.dumps({"jobs": jobs}).encode(), b""
        if tool == "squeue":
            if any(a.startswith("--jobs=") for a in argv) and "--format=%l|%C|%D|%m" in argv:
                return 0, (self.readback + "\n").encode(), b""
            if "--format=%F|%Q" in argv:
                asked = next(a for a in argv if a.startswith("--jobs="))[7:].split(",")
                return 0, "".join(f"{i}|{self.priority}\n" for i in asked).encode(), b""
            if "--format=%T" in argv:
                return 0, (self.states.pop(0) if self.states else "").encode(), b""
            if self.squeue_fails:
                return 1, b"", b"slurm_load_jobs error: Unable to contact slurm controller\n"
            return 0, self.queue.encode(), b""
        if tool == "sbatch":
            if "--test-only" in argv:
                return 0, b"", b"sbatch: Job 1 to start at ...\n"
            self.next_id += 1
            return 0, f"{self.next_id}\n".encode(), b""
        if tool == "sacct":
            return 0, self.sacct.encode(), b""
        if tool == "scontrol":
            return 0, self.scontrol.encode(), b""
        return 0, b"", b""

    def of(self, tool):
        return [c for c in self.calls if os.path.basename(c[0]) == tool]


@pytest.fixture
def broker(env):
    fake = FakeSlurm()
    run = env["tmp"] / "run"
    (run / "run").mkdir(parents=True)
    (run / "bin").mkdir()
    image = env["tmp"] / "img.sif"
    image.write_text("sif")
    template = B.JobTemplate(argv=["/usr/bin/apptainer", "exec", "--workdir", "/w", "--bind",
                                   "/x/walls.bashrc:/walls/bashrc:ro", str(image)],
                             rcfile_text="# rc\n", scaffold=None)
    tools = {t: f"/usr/bin/{t}" for t in B.TOOLS}
    b = B.Broker(S.Limits(max_jobs=3, max_submissions_per_day=4), tools, template, run, runner=fake,
                 rate=1000.0, burst=1000)
    b.fake = fake
    fake.root = b.root
    B.per_folder_since(b.root, create=True)     # as `start` does
    b.wait_poll = (0.0, 0.0)
    yield b
    b.close()


def _sbatch(b, args, script=SCRIPT, cwd="/proj", env=(("A", "1"),)):
    asked = []

    def ask(question):
        asked.append(question)
        return script

    code, out, err = b.handle("sbatch", cwd, list(args), list(env), ask)
    return code, out.decode(), err.decode(), asked


def test_broker_sbatch_writes_job_and_fixed_arguments(broker):
    code, out, err, asked = _sbatch(broker, ["--parsable", "-J", "n1", "sub/job.sh", "arg 1"])
    assert (code, out, asked) == (0, "501\n", ["want file 3"])
    argv = broker.fake.of("sbatch")[0]
    job_dir = broker.root / "jobs" / "1"
    assert argv[0] == "/usr/bin/sbatch" and argv[-2:] == [str(broker.wrapper), str(job_dir)]
    for fixed in ("--export=NIL", "--no-requeue", "--nodes=1", f"--chdir={job_dir}", "--output=wrapper-%j.log",
                  "--error=wrapper-%j.log", "--comment=walls:1", "--job-name=n1", "--time=15"):
        assert fixed in argv
    assert not any("job.sh" in a or "arg 1" in a or "/proj" in a for a in argv)  # nothing of the box's
    spec = json.loads((job_dir / "spec.json").read_text())
    assert spec["cwd"] == "/proj" and spec["args"] == ["arg 1"] and spec["output"] == "slurm-%j.out"
    assert (job_dir / "script").read_text() == SCRIPT
    assert (job_dir / "env").read_text() == "export A=1\n"
    assert (job_dir / "jobid").read_text() == "501\n"
    assert "python" in broker.wrapper.read_text() and " -I " in broker.wrapper.read_text()


def test_broker_sbatch_plain_output_and_stdin(broker):
    code, out, err, asked = _sbatch(broker, [])
    assert (code, out, asked) == (0, "Submitted batch job 501\n", ["want stdin"])
    assert "walls-job-log 501" in err and "error:" not in err


def test_broker_job_limit_counts_from_slurm(broker):
    broker.fake.queue = "1|RUNNING|walls:9\n2_[0-1]|PENDING|walls:8\n3|RUNNING|(null)\n"
    with pytest.raises(B.Refused, match="slurm.user_max_jobs = 3"):
        _sbatch(broker, ["--wrap", "true"])
    assert broker.fake.of("sbatch") == []
    broker.fake.queue = "1|RUNNING|walls:9\n3|RUNNING|(null)\n3|RUNNING|other\n"
    assert _sbatch(broker, ["--wrap", "true"])[0] == 0


def test_broker_refuses_when_squeue_fails(broker):
    broker.fake.squeue_fails = True
    with pytest.raises(B.Refused):
        _sbatch(broker, ["--wrap", "true"])
    broker.fake.squeue_fails = False
    broker.fake.queue = "not a job line\n"
    with pytest.raises(B.Refused):
        _sbatch(broker, ["--wrap", "true"])
    assert broker.fake.of("sbatch") == []


def test_broker_daily_limit(broker):
    for _ in range(4):
        assert _sbatch(broker, ["--wrap", "true"])[0] == 0
    with pytest.raises(B.Refused, match="max_submissions_per_day"):
        _sbatch(broker, ["--wrap", "true"])


def test_broker_dependency_must_be_own_live_job(broker):
    broker.fake.queue = "7|RUNNING|(null)\n"
    assert _sbatch(broker, ["--dependency=afterok:7", "--wrap", "x"])[0] == 0
    with pytest.raises(B.Refused):
        _sbatch(broker, ["--dependency=afterok:8", "--wrap", "x"])


def test_broker_read_back_cancels_job_over_limit(broker):
    broker.fake.readback = "7-00:00:00|1|1|1G"
    with pytest.raises(B.Refused, match="stopped before it ran"):
        _sbatch(broker, ["--wrap", "true"])
    assert broker.fake.of("scancel")[0][1:] == ["501"]
    broker.fake.readback = "15:00|1|1|64G"
    with pytest.raises(B.Refused, match="memory became 64G"):
        _sbatch(broker, ["--wrap", "true"])


def test_broker_test_only_leaves_no_trace(broker):
    code, out, err, _ = _sbatch(broker, ["--test-only", "--wrap", "true"])
    assert code == 0 and "to start at" in err
    assert list((broker.root / "jobs").iterdir()) == []


def test_broker_scancel_only_box_jobs(broker):
    broker.fake.queue = "5|RUNNING|walls:1\n6|RUNNING|(null)\n"
    assert broker.handle("scancel", "/", ["--verbose", "5"], [], None)[0] == 0
    assert broker.fake.of("scancel")[0] == ["/usr/bin/scancel", "--verbose", "5"]
    for foreign in ("6", "99"):
        with pytest.raises(B.Refused):
            broker.handle("scancel", "/", [foreign], [], None)
    assert len(broker.fake.of("scancel")) == 1


def test_broker_queries_and_unknown_command(broker):
    broker.handle("squeue", "/", ["-h"], [], None)
    assert broker.fake.calls[-1] == ["/usr/bin/squeue", "--me", "--noheader"]
    broker.handle("sacct", "/", ["-j", "5"], [], None)
    assert broker.fake.calls[-1] == ["/usr/bin/sacct", f"--user={broker.user}", "--jobs=5"]
    with pytest.raises(B.Refused):
        broker.handle("srun", "/", ["hostname"], [], None)


def test_broker_job_log(broker):
    _sbatch(broker, ["--wrap", "true"])
    assert b"no log yet" in broker.handle("walls-job-log", "/", ["501"], [], None)[2]
    (broker.root / "jobs" / "1" / "wrapper-501.log").write_bytes(b"line\n\x1b[31mred\x07\n")
    assert broker.handle("walls-job-log", "/", ["501"], [], None)[1] == b"line\n[31mred\n"
    with pytest.raises(B.Refused):
        broker.handle("walls-job-log", "/", ["777"], [], None)
    with pytest.raises(B.Refused):
        broker.handle("walls-job-log", "/", ["../1"], [], None)


@pytest.mark.skipif(not shutil.which("perl"), reason="needs perl")
def test_shim_round_trip_over_socket(broker, env):
    """The perl client against a live broker socket."""
    if subprocess.run(["perl", *shim.PERL_MODULES, "-e1"], capture_output=True).returncode:
        pytest.skip("perl lacks the modules")
    broker.start()
    bin_dir = env["tmp"] / "shims"
    bin_dir.mkdir()
    shim.install(bin_dir, str(broker.run_dir / "run" / "sock"))
    script = env["proj"] / "job.sh"
    script.write_text(SCRIPT)
    run = lambda *a, **kw: subprocess.run(list(a), capture_output=True, text=True, cwd=env["proj"],
                                          env={"PATH": os.environ["PATH"], "MYVAR": "v w"}, **kw)
    res = run(str(bin_dir / "sbatch"), "--parsable", "job.sh")
    assert (res.returncode, res.stdout) == (0, "501\n"), res.stderr
    assert "export MYVAR='v w'\n" in (broker.root / "jobs" / "1" / "env").read_text()
    assert json.loads((broker.root / "jobs" / "1" / "spec.json").read_text())["cwd"] == str(env["proj"])
    res = run(str(bin_dir / "sbatch"), "--parsable", input=SCRIPT)
    assert (res.returncode, res.stdout) == (0, "502\n"), res.stderr
    res = run(str(bin_dir / "sbatch"), "missing.sh")
    assert res.returncode == 77 and "Unable to open file missing.sh" in res.stderr
    assert res.stderr.startswith("walls: refused (never): ")
    res = run(str(bin_dir / "sbatch"), "--uid=0", "job.sh")
    assert res.returncode == 77 and "--uid is not allowed" in res.stderr
    res = run(str(bin_dir / "squeue"), "--me")
    assert res.returncode == 0
    res = run(str(bin_dir / "srun"), "hostname")
    assert res.returncode == 1 and "not available" in res.stderr
    broker.fake.states = ["RUNNING\n"]
    broker.fake.sacct = "FAILED|3:0\n"
    res = run(str(bin_dir / "sbatch"), "--wait", "--wrap", "exit 3")
    assert (res.returncode, res.stdout) == (3, "Submitted batch job 503\n"), res.stderr
    res = run(str(bin_dir / "scontrol"), "show", "job", "999")
    assert res.returncode == 1 and "not submitted from a walls box" in res.stderr
    log = [json.loads(line) for line in (broker.root / "broker.log").read_text().splitlines()]
    assert [e["cmd"] for e in log][:2] == ["sbatch", "sbatch"]


def test_protocol_refuses_malformed_requests(broker):
    import io

    for raw in (b"hello\n", b"walls-slurm 1\ncmd !!!\nend\n", b"walls-slurm 1\nend\n",
                b"walls-slurm 1\nbogus eA==\nend\n", b"walls-slurm 1\ncmd eA==\n"):
        with pytest.raises(B.Refused):
            B._read_request(io.BytesIO(raw))
    with pytest.raises(B.Refused):
        B._read_script(io.BytesIO(b"noscript " + b"bm8=" + b"\n"))


# --------------------------------------------------------------------------
# The job runner
# --------------------------------------------------------------------------

def test_job_argv(broker, env):
    _sbatch(broker, ["-o", "out-%j.txt", "-D", "sub", "job.sh", "x"])
    job_dir = str(broker.root / "jobs" / "1")
    environ = {"SLURM_JOB_ID": "501", "SLURM_ARRAY_TASK_ID": "2", "SLURM_CONF": "/etc/slurm/slurm.conf",
               "SLURM_SUBMIT_DIR": "/ledger", "SLURM_JWT": "secret", "TMPDIR": "/tmp/501", "USER": "u",
               "LD_PRELOAD": "/evil.so"}
    argv, vars_path, vars_text = B.job_argv(job_dir, environ)
    assert argv[:2] == ["/usr/bin/apptainer", "exec"]
    work = argv[argv.index("--workdir") + 1]
    assert re.fullmatch(r"/tmp/501/walls-work-[0-9a-f]{16}", work)
    assert f"{job_dir}/rcfile:/walls/bashrc:ro" in argv and "/x/walls.bashrc:/walls/bashrc:ro" not in argv
    assert "--pid" in argv and "--ipc" in argv
    assert f"{job_dir}/script:/walls/job/script:ro" in argv
    k = argv.index(str(env["tmp"] / "img.sif"))
    assert argv[k + 1:k + 3] == ["bash", "-c"] and argv[k + 4:] == ["walls", "/walls/job/script", "x"]
    assert vars_path == work.replace("walls-work-", "walls-job-vars-")
    assert B.job_argv(job_dir, environ)[1] != vars_path       # a fresh name each time
    assert "export SLURM_JOB_ID=501\n" in vars_text and "export SLURM_SUBMIT_DIR=/proj\n" in vars_text
    assert "export WALLS_CWD=/proj/sub\n" in vars_text and "export WALLS_OUT=out-501.txt\n" in vars_text
    for leaked in ("SLURM_CONF", "SLURM_JWT", "LD_PRELOAD", "/ledger"):
        assert leaked not in vars_text and leaked not in " ".join(argv)


def test_job_argv_only_reads_the_ledger(broker, env):
    outside = env["tmp"] / "fake"
    outside.mkdir()
    (outside / "spec.json").write_text(json.dumps({"version": 1, "argv": ["/bin/sh"]}))
    with pytest.raises(LaunchError):
        B.job_argv(str(outside), {})
    with pytest.raises(LaunchError):
        B.job_argv(str(broker.root / "jobs"), {})


def test_wrapper_does_not_import_from_the_current_folder(env):
    """A walls package planted in the job's working folder must not be run."""
    planted = env["proj"] / "walls"
    planted.mkdir()
    (planted / "__init__.py").write_text("raise SystemExit('PLANTED CODE RAN')\n")
    (planted / "cli.py").write_text("raise SystemExit('PLANTED CODE RAN')\n")
    text = B.wrapper_text(str(env["home"]), "u")
    wrapper = env["tmp"] / "wrapper.sh"
    wrapper.write_text(text)
    wrapper.chmod(0o700)
    res = subprocess.run([str(wrapper), str(env["tmp"] / "nojob")], capture_output=True, text=True,
                         cwd=env["proj"], env={"PYTHONPATH": str(env["proj"]), "PYTHONSTARTUP": "/x"})
    assert "PLANTED CODE RAN" not in res.stdout + res.stderr
    assert "not a job folder" in res.stderr


# --------------------------------------------------------------------------
# Launch
# --------------------------------------------------------------------------

def _launch(env, **kw):
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    return build_command(cfg, env["proj"], apptainer="apptainer", user="u", aliases=[], host_prompt="p",
                         environ={"HOME": str(env["home"]), "PATH": "/usr/bin", "TERM": "xterm"}, **kw)


def test_build_command_slurm_binds(env):
    plain = _launch(env)
    assert "/walls/slurm" not in " ".join(plain.argv) and "/walls/slurm" not in plain.rcfile_text
    launch = _launch(env, slurm_bin="/r/bin", slurm_run="/r/run", pass_env=False)
    assert "/r/bin:/walls/slurm/bin:ro" in launch.argv and "/r/run:/walls/slurm/run:ro" in launch.argv
    assert 'export PATH=/walls/slurm/bin:/walls/info/bin:"$PATH"' in launch.rcfile_text
    assert "TERM=xterm" in plain.argv and "TERM=xterm" not in launch.argv
    assert launch.box_argv == launch.argv[:len(launch.box_argv)] and launch.box_argv[-1].endswith(".sif")


def test_check_safe(env, monkeypatch):
    tools = {t: f"/usr/bin/{t}" for t in B.TOOLS}
    launch = _launch(env)
    B.check_safe(launch, tools, "/usr/bin/apptainer")
    with pytest.raises(LaunchError, match="Apptainer"):
        B.check_safe(launch, tools, str(env["proj"] / "bin" / "apptainer"))
    with pytest.raises(LaunchError, match="sbatch"):
        B.check_safe(launch, {**tools, "sbatch": str(env["proj"] / "sbatch")}, "/usr/bin/apptainer")
    monkeypatch.setattr(B, "package_parent", lambda: str(env["proj"] / "src"))
    with pytest.raises(LaunchError, match="walls is installed in"):
        B.check_safe(launch, tools, "/usr/bin/apptainer")
    monkeypatch.undo()
    monkeypatch.setenv("WALLS_HOME", str(env["home"] / "my walls"))
    with pytest.raises(LaunchError, match="characters"):
        B.check_safe(launch, tools, "/usr/bin/apptainer")


def test_ledger_cannot_be_made_writable(env):
    cfg = C.effective({}, str(env["proj"]))
    ledger = B.ledger_root()
    (ledger / "jobs").mkdir(parents=True)
    for p in (ledger, ledger / "jobs"):
        with pytest.raises(LaunchError):
            check_writable(p, cfg, env["home"], "read-write mount")


def test_resolve_tools(env):
    cfg = C.effective({}, str(env["proj"]))
    cfg["slurm"]["bin_dir"] = str(env["tmp"] / "nowhere")
    with pytest.raises(LaunchError, match="slurm.bin_dir"):
        B.resolve_tools(cfg)


def test_cli_dry_run_with_slurm(env, monkeypatch):
    monkeypatch.chdir(env["proj"])
    res = CliRunner().invoke(walls, ["run", "--slurm", "--workdir", "/work", "--no-aliases", "--dry-run"])
    assert res.exit_code == 0, res.output
    assert "/walls/slurm/bin:ro" in res.output and "a Slurm broker would run" in res.output
    assert "slurm.account" in res.output
    res = CliRunner().invoke(walls, ["run", "--no-slurm", "--workdir", "/work", "--no-aliases", "--dry-run"])
    assert "/walls/slurm" not in res.output


# --------------------------------------------------------------------------
# sbatch --wait, scontrol show job, pruning, 'walls slurm'
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("COMPLETED|0:0\n", 0),
    ("FAILED|7:0\n", 7),
    ("CANCELLED by 6358|0:0\n", 1),
    ("TIMEOUT|0:0\n", 1),
    ("FAILED|0:9\n", 137),
    ("COMPLETED|0:0\nFAILED|3:0\nFAILED|5:0\n", 5),   # an array: the highest
    ("COMPLETED|0:0\nRUNNING|0:0\n", None),
    ("", None),
])
def test_final_exit_code(text, expected):
    assert S.final_exit_code(text) == expected


def test_wait_is_not_a_real_sbatch_option_and_not_for_the_script(broker):
    plan = S.plan_sbatch(S.parse_sbatch(["-W", "--wrap", "true"]), None, S.Limits())
    assert plan.wait and not any("wait" in o for o in plan.options)
    with pytest.raises(S.PolicyError, match="#SBATCH"):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), "#!/bin/sh\n#SBATCH --wait\n", S.Limits())


def test_broker_wait_returns_the_exit_code_and_sends_the_id_first(broker):
    broker.fake.states = ["PENDING\n", "RUNNING\n", "COMPLETING\n", "FAILED\n"]
    broker.fake.sacct = "FAILED|7:0\n"
    peer = B.Peer()
    code, out, err = broker.handle("sbatch", "/proj", ["--wait", "--wrap", "exit 7"], [], None, peer)
    assert (code, out, err) == (7, b"", b"")
    assert peer.sent[0][0] == b"Submitted batch job 501\n"
    assert not any("--wait" in a for a in broker.fake.of("sbatch")[0])
    assert len([c for c in broker.fake.of("squeue") if "--format=%T" in c]) == 4
    assert broker.fake.of("sacct")[-1][-2:] == ["--jobs=501", "--format=state,exitcode"]


def test_broker_wait_when_the_job_has_left_squeue(broker):
    broker.fake.sacct = "COMPLETED|0:0\n"
    assert broker.handle("sbatch", "/proj", ["-W", "--parsable", "--wrap", "true"], [], None)[0] == 0


def test_broker_wait_gives_up_when_the_state_cannot_be_read(broker):
    code, _out, err = broker.handle("sbatch", "/proj", ["-W", "--wrap", "true"], [], None)
    assert code == 1 and b"stopped waiting for job 501" in err
    assert len(broker.fake.of("sacct")) == 6


def test_broker_wait_stops_when_the_command_goes_away(broker):
    class Gone(B.Peer):
        def gone(self, timeout):
            return True

    broker.fake.states = ["RUNNING\n"] * 50
    assert broker.handle("sbatch", "/proj", ["-W", "--wrap", "true"], [], None, Gone())[0] == 1
    assert not broker.fake.of("scancel") and not broker.fake.of("sacct")


RECORD = """JobId={id} {array}JobName=n1
   UserId={user}(1000) GroupId=g(1000) MCS_label=default
   JobState=RUNNING Reason=None Dependency=(null)
   BatchHost=cn-1
   Command=/home/u/.walls/slurm/wrapper-abc.sh /home/u/.walls/slurm/jobs/1
   SubmitLine=sbatch --parsable --export=NIL /home/u/.walls/slurm/wrapper-abc.sh
   WorkDir=/home/u/.walls/slurm/jobs/1
   StdErr=/home/u/.walls/slurm/jobs/1/wrapper-{id}.log
   StdIn=/dev/null
   StdOut=/home/u/.walls/slurm/jobs/1/wrapper-{id}.log
   Comment=walls:1
"""


def test_plan_scontrol():
    assert S.plan_scontrol(["show", "job", "12"]) == ([], "12")
    assert S.plan_scontrol(["-d", "show", "jobid", "12_3"]) == (["--details"], "12_3")
    for bad in (["show", "job"], ["show", "node", "x"], ["update", "job", "12"], ["show", "job", "12", "13"],
                ["show", "job", "x"], ["-o", "show", "job", "12"], ["show", "job", "12", "TimeLimit=9"],
                ["hold", "12"], ["--uid=0", "show", "job", "12"]):
        with pytest.raises(S.PolicyError):
            S.plan_scontrol(bad)


def test_broker_scontrol_shows_the_job_as_the_box_knows_it(broker):
    _sbatch(broker, ["--parsable", "-o", "out/%x-%j.txt", "sub/job.sh", "a b"])
    broker.fake.scontrol = RECORD.format(id="501", array="", user=broker.user)
    code, out, _ = broker.handle("scontrol", "/", ["show", "job", "501"], [], None)
    text = out.decode()
    assert code == 0 and broker.fake.calls[-1] == ["/usr/bin/scontrol", "show", "job", "501"]
    assert "   Command=/proj/sub/job.sh a b\n" in text
    assert "   WorkDir=/proj\n" in text
    assert "   StdOut=/proj/out/job.sh-501.txt\n" in text and "   StdErr=/proj/out/job.sh-501.txt\n" in text
    assert "   StdIn=/dev/null\n" in text
    assert ".walls" not in text and "SubmitLine" not in text and "JobState=RUNNING" in text


def test_broker_scontrol_array_tasks_and_wrap(broker):
    _sbatch(broker, ["--parsable", "--array=0-1", "--wrap", "true"], script=None)
    one = RECORD.format(id="502", array="ArrayJobId=501 ArrayTaskId=1 ", user=broker.user)
    pending = RECORD.format(id="501", array="ArrayJobId=501 ArrayTaskId=0-1 ", user=broker.user)
    broker.fake.scontrol = one + "\n" + pending
    text = broker.handle("scontrol", "/", ["show", "job", "501"], [], None)[1].decode()
    assert "Command=(null)" in text
    assert "StdOut=/proj/slurm-501_1.out" in text and "StdOut=/proj/slurm-501_%a.out" in text


def test_broker_scontrol_refuses_other_jobs(broker):
    with pytest.raises(B.Refused, match="not submitted from a walls box"):
        broker.handle("scontrol", "/", ["show", "job", "77"], [], None)
    assert not broker.fake.of("scontrol")
    _sbatch(broker, ["--parsable", "job.sh"])
    broker.fake.scontrol = RECORD.format(id="501", array="", user="someoneelse")
    with pytest.raises(S.PolicyError, match="not one of your jobs"):
        broker.handle("scontrol", "/", ["show", "job", "501"], [], None)


def test_prune_removes_old_finished_jobs_only(broker):
    for _ in range(3):
        _sbatch(broker, ["--parsable", "job.sh"])
    jobs = broker.root / "jobs"
    (jobs / "9").mkdir()                       # a submission that failed half way
    old = 1_000_000.0
    for n in ("1", "2"):
        os.utime(jobs / n / "jobid", (old, old))
    os.utime(jobs / "9", (old, old))
    (broker.root / "broker.log").write_text("x" * (B.MAX_BROKER_LOG + 1))
    removed = B.prune(broker.root, {"502"}, 14)
    assert removed == 2
    assert sorted(p.name for p in jobs.iterdir()) == ["2", "3"]   # 2 is live, 3 is recent
    assert (broker.root / "broker.log.1").exists() and not (broker.root / "broker.log").exists()
    assert [j.job_id for j in B.ledger_jobs(broker.root)] == ["502", "503"]


def test_broker_prunes_when_it_starts(broker):
    _sbatch(broker, ["--parsable", "job.sh"])
    os.utime(broker.root / "jobs" / "1" / "jobid", (1_000_000.0, 1_000_000.0))
    broker._prune()
    assert not (broker.root / "jobs" / "1").exists()
    _sbatch(broker, ["--parsable", "job.sh"])
    # a number is not used again
    os.utime(broker.root / "jobs" / "2" / "jobid", (1_000_000.0, 1_000_000.0))
    broker.fake.squeue_fails = True            # live jobs unknown: nothing is removed
    broker._prune()
    assert (broker.root / "jobs" / "2").exists()


def test_cli_slurm_jobs_log_and_prune(broker, env, monkeypatch):
    _sbatch(broker, ["--parsable", "-J", "first", "job.sh"])
    _sbatch(broker, ["--parsable", "-J", "second", "job.sh"])
    broker._log("sbatch", ["--uid=0", "a b"], 1, b"walls: sbatch option --uid is not allowed in a box\n")
    broker._log("squeue", [], 0, b"")
    broker.fake.queue = "502|RUNNING|walls:2\n"
    broker.fake.sacct = "501|COMPLETED\n"
    monkeypatch.setattr(B, "host_slurm", lambda cfg: ({t: f"/usr/bin/{t}" for t in B.TOOLS}, broker.fake))
    runner = CliRunner()
    res = runner.invoke(walls, ["slurm", "jobs"])
    assert res.exit_code == 0, res.output
    lines = res.output.splitlines()
    assert lines[0].split() == ["JOBID", "STATE", "SUBMITTED", "NAME", "SUBMITTED", "FROM"]
    assert lines[1].split()[:2] == ["501", "COMPLETED"] and lines[1].split()[-2:] == ["first", "/proj"]
    assert lines[2].split()[:2] == ["502", "RUNNING"]
    res = runner.invoke(walls, ["slurm", "log", "--refused"])
    assert "sbatch --uid=0 'a b'" in res.output and "--uid is not allowed" in res.output
    assert "squeue" not in res.output
    assert "squeue" in runner.invoke(walls, ["slurm", "log"]).output
    res = runner.invoke(walls, ["slurm", "prune", "--days", "0"])
    assert res.exit_code == 0 and "Removed 1 job record(s)." in res.output
    assert [j.job_id for j in B.ledger_jobs()] == ["502"]
    broker.fake.squeue_fails = True
    res = runner.invoke(walls, ["slurm", "prune", "--days", "0"])
    assert res.exit_code != 0 and "nothing was removed" in res.output


def test_check_line(env):
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    launch = build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="")
    ok, msg = B.slurm_check(cfg, launch, None)
    assert ok is True and "off" in msg
    cfg["slurm"]["enabled"] = True
    cfg["slurm"]["bin_dir"] = str(env["tmp"] / "nowhere")
    ok, msg = B.slurm_check(cfg, launch, None)
    assert ok is False and "was not found" in msg


# --------------------------------------------------------------------------
# Findings of the adversarial review of the plan
# --------------------------------------------------------------------------

def test_trailing_newline_is_not_accepted():
    for bad in (["12\n"], ["12_3\n"]):
        with pytest.raises(S.PolicyError):
            S.plan_scancel(bad)
        with pytest.raises(S.PolicyError):
            S.plan_scontrol(["show", "job", *bad])
    assert S.plan_sbatch(S.parse_sbatch(["job\n"]), SCRIPT, S.Limits()).job_name == "sbatch"
    assert S.job_environment(None, [("A\n", "1"), ("B", "2")]) == [("B", "2")]


def test_parse_jobs_reads_hetjobs():
    assert [j.job_id for j in S.parse_jobs("123+0|RUNNING|\n123+1|RUNNING|\n")] == ["123", "123"]
    assert B.clean_env()["SLURM_BITSTR_LEN"] == "0"


def test_log_is_bounded_and_printable(broker):
    broker._log("squ\neue\x1b[2K", ["a" * 5000, "\x1b[1A", *["x"] * 100], 1, b"bad\x1b[2K\nline two\n")
    entry = json.loads((broker.root / "broker.log").read_text())
    assert entry["cmd"] == "squ?eue?[2K"
    assert len(entry["args"]) == B.LOG_ARGS + 1 and len(entry["args"][0]) == B.LOG_ARG + 3
    assert entry["args"][1] == "?[1A" and entry["message"] == "bad?[2K\nline two\n"
    (broker.root / "broker.log").write_text("x" * (B.MAX_BROKER_LOG + 1))
    broker._log("squeue", [], 0, b"")
    assert (broker.root / "broker.log.1").stat().st_size > B.MAX_BROKER_LOG
    assert len((broker.root / "broker.log").read_text().splitlines()) == 1


def test_cli_log_shows_no_control_characters(broker):
    (broker.root / "broker.log").write_text(json.dumps(
        {"time": "t", "cmd": "x\nforged", "args": ["\x1b[1A"], "exit": 1, "message": "m\x1b[2K"}) + "\n")
    out = CliRunner().invoke(walls, ["slurm", "log"]).output
    assert "\x1b" not in out and "x?forged" in out and len(out.splitlines()) == 2


def test_a_waiting_client_that_sends_data_counts_as_gone():
    import socket as so
    a, b = so.socketpair()
    peer = B._SocketPeer(a, threading.BoundedSemaphore(1))
    assert peer.gone(0.01) is False
    b.sendall(b"x")
    assert peer.gone(5.0) is True
    a.close(), b.close()


def test_wait_keeps_waiting_while_slurm_does_not_answer(broker):
    answers = iter([(1, ""), (0, "RUNNING|0:0\n"), (1, ""), (0, "COMPLETED|0:0\n")])
    fake = broker.fake

    def runner(argv):
        if os.path.basename(argv[0]) == "sacct":
            fake.calls.append(argv)
            code, text = next(answers)
            return code, text.encode(), b""
        return fake(argv)

    broker._run = runner
    assert broker.handle("sbatch", "/proj", ["-W", "--wrap", "true"], [], None)[0] == 0
    assert len(fake.of("sacct")) == 4


def test_bytes_that_are_not_utf8_do_not_break_a_submission(broker):
    raw = b"#!/bin/sh\necho \xff\n".decode("utf-8", "surrogateescape")
    code, _out, _err, _ = _sbatch(broker, ["--parsable", "job.sh"], script=raw,
                                  env=(("V", b"\xfe".decode("utf-8", "surrogateescape")),))
    assert code == 0
    assert (broker.root / "jobs" / "1" / "script").read_bytes() == b"#!/bin/sh\necho \xff\n"
    assert b"\xfe" in (broker.root / "jobs" / "1" / "env").read_bytes()


def test_failed_write_leaves_no_job_folder(broker, monkeypatch):
    real = B._write_atomic

    def failing(path, text, mode):
        if path.name == "env":
            raise OSError("disk full")
        real(path, text, mode)

    monkeypatch.setattr(B, "_write_atomic", failing)
    with pytest.raises(OSError):
        _sbatch(broker, ["job.sh"])
    assert list((broker.root / "jobs").iterdir()) == []


def test_sbatch_timeout_keeps_the_job_folder_and_its_number(broker):
    fake = broker.fake
    broker._run = lambda argv: (B.TIMED_OUT, b"", b"late\n") if argv[0].endswith("sbatch") else fake(argv)
    code, _out, err = broker.answer("sbatch", "/proj", ["--wrap", "true"], [], None)
    assert code == 75 and b"given up" in err
    assert (broker.root / "jobs" / "1" / "script").exists()
    broker._run = fake
    _sbatch(broker, ["--parsable", "job.sh"])
    assert (broker.root / "jobs" / "2" / "jobid").exists()


def test_daily_count_that_cannot_be_read_refuses(broker):
    (broker.root / "submissions.json").write_text("{not json")
    with pytest.raises(B.Refused, match="cannot be read"):
        _sbatch(broker, ["job.sh"])
    assert not broker.fake.of("sbatch")


def test_dependency_on_a_box_job_that_has_ended(broker):
    _sbatch(broker, ["--parsable", "job.sh"])          # 501, not in the queue any more
    assert _sbatch(broker, ["--parsable", "--dependency=afterok:501", "job.sh"])[0] == 0
    with pytest.raises(B.Refused, match="--dependency"):
        _sbatch(broker, ["--parsable", "--dependency=afterok:77", "job.sh"])


def test_job_log_matches_the_task_exactly_and_reads_only_the_end(broker):
    _sbatch(broker, ["--parsable", "--array=1-3", "job.sh"])
    d = broker.root / "jobs" / "1"
    (d / "wrapper-501_1.log").write_text("one\n")
    (d / "wrapper-501_10.log").write_text("ten\n")
    assert broker.handle("walls-job-log", "/", ["501_1"], [], None)[1] == b"one\n"
    assert b"ten" in broker.handle("walls-job-log", "/", ["501"], [], None)[1]
    (d / "wrapper-501_1.log").write_bytes(b"a" * (B.MAX_LOG + 10) + b"end\n")
    out = broker.handle("walls-job-log", "/", ["501_1"], [], None)[1]
    assert len(out) == B.MAX_LOG and out.endswith(b"end\n")


def test_check_safe_covers_box_home_and_mounts_inside_an_installation(env, monkeypatch):
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    launch = build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="")
    tools = {t: f"/usr/bin/{t}" for t in B.TOOLS}
    home = os.path.realpath(os.path.expanduser(cfg["paths"]["home"]))
    with pytest.raises(LaunchError, match="Apptainer"):
        B.check_safe(launch, tools, os.path.join(home, "bin", "apptainer"), cfg)
    inst = env["tmp"] / "inst"
    (inst / "lib").mkdir(parents=True)
    monkeypatch.setattr(B, "package_parent", lambda: str(inst))
    launch.mounts[str(inst / "lib")] = "rw"
    with pytest.raises(LaunchError, match="walls is installed in"):
        B.check_safe(launch, tools, "/usr/bin/apptainer", cfg)


def test_run_folder_is_refused_inside_a_mount(env, monkeypatch):
    import tempfile

    # A TMPDIR longer than 60 characters is not used (socket paths are short), and
    # pytest's own folder gets that long once its run number has three digits.
    short = Path(tempfile.mkdtemp(prefix="walls-test-", dir="/tmp"))
    try:
        monkeypatch.setenv("TMPDIR", str(short))
        with pytest.raises(LaunchError, match="temporary files"):
            B.make_run_dir([str(short)])
        run = B.make_run_dir(["/somewhere/else"])
        assert run.parent == short
        shutil.rmtree(run)
    finally:
        shutil.rmtree(short)


def test_wrapper_passes_walls_home_and_keeps_the_python_as_started(monkeypatch):
    import sys
    monkeypatch.setenv("WALLS_HOME", "/data/my walls")
    text = B.wrapper_text("/home/u", "u")
    assert "export WALLS_HOME='/data/my walls'\n" in text
    assert f"exec {os.path.abspath(sys.executable)} -I" in text
    monkeypatch.delenv("WALLS_HOME")
    assert "WALLS_HOME" not in B.wrapper_text("/home/u", "u")


def test_job_shell_opens_the_output_before_reading_anything_of_the_box():
    shell = B._JOB_SHELL
    assert shell.index('exec >"$WALLS_OUT"') < shell.index(". /walls/bashrc") < shell.index(". /walls/job/env")


# --------------------------------------------------------------------------
# Connection cap, request rate, the lock, and walls as the parent of the box
# --------------------------------------------------------------------------

def _request(path, cmd, args=()):
    """Send one request to a broker socket; return the open socket."""
    import base64
    import socket as so

    b64 = lambda t: base64.b64encode(t.encode()).decode()
    s = so.socket(so.AF_UNIX, so.SOCK_STREAM)
    s.connect(path)
    lines = ["walls-slurm 1", f"cmd {b64(cmd)}", f"cwd {b64('/')}", *[f"arg {b64(a)}" for a in args], "end"]
    try:
        s.sendall(("\n".join(lines) + "\n").encode())
    except BrokenPipeError:
        pass                    # a broker at its connection cap answers and closes without reading
    return s


def _answer(sock):
    import base64

    data = b""
    while not data.endswith(b"\n") or b"\nx " not in b"\n" + data:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    sock.close()
    err = b"".join(base64.b64decode(l[2:]) for l in data.splitlines() if l.startswith(b"e "))
    code = [int(l[2:]) for l in data.splitlines() if l.startswith(b"x ")]
    return (code[0] if code else None), err.decode()


def test_connection_cap(broker):
    gate = threading.Event()
    fake = broker.fake

    def slow(argv):
        gate.wait(10)
        return fake(argv)

    broker._run = slow
    broker.start()
    path = str(broker.run_dir / "run" / "sock")
    held = [_request(path, "squeue") for _ in range(B.MAX_CONNECTIONS)]
    import time
    deadline = time.time() + 5
    while broker._slots._value and time.time() < deadline:   # all eight are being served
        time.sleep(0.01)
    code, err = _answer(_request(path, "squeue"))
    assert code == 75 and err == "walls: refused (later): too many Slurm requests at once; try again\n"
    gate.set()
    assert [_answer(s)[0] for s in held] == [0] * B.MAX_CONNECTIONS
    assert _answer(_request(path, "squeue"))[0] == 0          # and the slots come back


def test_request_rate_delays_and_does_not_refuse(env):
    import time
    fake = FakeSlurm()
    run = env["tmp"] / "run2"
    (run / "run").mkdir(parents=True)
    b = B.Broker(S.Limits(), {t: f"/usr/bin/{t}" for t in B.TOOLS},
                 B.JobTemplate(argv=["/a", "exec", "/i.sif"], rcfile_text="", scaffold=None), run,
                 runner=fake, rate=20.0, burst=2)
    try:
        b.start()
        path = str(run / "run" / "sock")
        start = time.monotonic()
        codes = [_answer(_request(path, "squeue"))[0] for _ in range(6)]
        took = time.monotonic() - start
    finally:
        b.close()
    assert codes == [0] * 6                 # none refused
    assert took >= 0.15                     # 2 at once, 4 more at 20 a second


def test_submissions_wait_for_the_ledger_lock(broker):
    import fcntl
    import time
    done = []
    with open(broker.root / "lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        t = threading.Thread(target=lambda: done.append(_sbatch(broker, ["--parsable", "job.sh"])[0]))
        t.start()
        time.sleep(0.3)
        assert not done and not broker.fake.of("sbatch")     # nothing counted or submitted meanwhile
        fcntl.flock(fh, fcntl.LOCK_UN)
    t.join(5)
    assert done == [0]


def test_walls_as_parent_returns_the_exit_code_and_cleans_up(broker):
    import sys
    broker.start()
    assert broker.run_box([sys.executable, "-c", "import sys; sys.exit(7)"]) == 7
    # on NFS a socket that is still held open leaves a file .nfs...; nothing else may be left
    assert not [f for _, _, files in os.walk(broker.run_dir) for f in files if not f.startswith(".nfs")]


@pytest.mark.parametrize("signame,expected", [("SIGTERM", 143), ("SIGHUP", 129), ("SIGINT", 130), ("SIGQUIT", 131)])
def test_walls_as_parent_signals(broker, signame, expected):
    """Every one of them reaches the box, which is in a session of its own."""
    import signal
    signum = getattr(signal, signame)
    before = signal.getsignal(signum)
    given_up = threading.Event()

    def send() -> None:
        # Once walls has its own handler, not a set time after the start: on a
        # busy machine the box is not started within that time, and a signal
        # that comes before the handler is the caller's to deal with.
        for _ in range(600):
            if signal.getsignal(signum) is not before or given_up.is_set():
                break
            time.sleep(0.05)
        time.sleep(0.2)
        if not given_up.is_set():
            os.kill(os.getpid(), signum)

    sender = threading.Thread(target=send, daemon=True)
    sender.start()
    try:
        # sleep, not a Python: one that is still starting when the signal comes ends with 1, not by the signal
        rc = broker.run_box(["sleep", "15"])
    finally:
        given_up.set()
        sender.join(5)
    assert rc == expected
    assert signal.getsignal(signum) is before


def test_nothing_of_slurm_without_slurm_access(env, monkeypatch):
    cfg = C.effective({}, str(env["proj"]))
    cfg["mounts"]["workdir"] = "/work"
    launch = build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="")
    assert not any("/walls/slurm" in a for a in launch.argv) and "/walls/slurm" not in launch.rcfile_text
    ran = []
    monkeypatch.setattr("walls.launch.prepare", lambda l: None)
    monkeypatch.setattr("walls.launch.supervise", lambda argv, **kw: ran.append(argv[0]) or 3)
    from walls.launch import execute
    with pytest.raises(SystemExit) as exc:
        execute(launch)
    assert ran == ["apptainer"] and exc.value.code == 3      # the box's exit code, no broker


@pytest.mark.skipif(not shutil.which("perl"), reason="needs perl")
def test_shim_base64_matches_python(tmp_path):
    """The client's own base64 (it uses no MIME::Base64) agrees with Python's."""
    import base64
    start, end = shim.CLIENT.index("sub b64"), shim.CLIENT.index("my $req =")
    prog = tmp_path / "b64.pl"
    prog.write_text("use strict; use warnings; binmode(STDIN); binmode(STDOUT);\n" + shim.CLIENT[start:end]
                    + 'if ($ARGV[0] eq "enc") { local $/; my $d = <STDIN>; print b64($d); }\n'
                    + 'else { while (my $l = <STDIN>) { chomp $l; print unb64($l); } }\n')
    run = lambda mode, data: subprocess.run(["perl", str(prog), mode], input=data, capture_output=True, check=True).stdout
    for n in [*range(0, 140), 32767, 32768, 32769, 100000]:
        data = bytes((7 * i + n) % 256 for i in range(n))
        assert run("enc", data) == base64.b64encode(data), n
        lines = b"".join(base64.b64encode(data[k:k + 32768]) + b"\n" for k in range(0, n, 32768))
        assert run("dec", lines) == data, n


# --------------------------------------------------------------------------
# Limits a box can read, phase 0: fixes it depends on
# --------------------------------------------------------------------------

def _answer_sbatch(b, args, script=SCRIPT, cwd="/proj", env=(("A", "1"),)):
    """As `_sbatch`, but a refusal comes back as the box would see it."""
    code, out, err = b.answer("sbatch", cwd, list(args), list(env), lambda question: script)
    return code, out.decode(), err.decode()


def test_option_values_are_capped():
    long_array = ",".join(["0"] * 3000)                       # one task, 6 KiB
    long_dep = "afterok:" + ":".join(["12345678"] * 600)      # one job, 5 KiB
    for args in (["--array", long_array], [f"--array={long_array}"], ["-a" + long_array],
                 [f"--dependency={long_dep}"], ["-J", "n" * 5000], ["-p", ",".join(["short"] * 1000)]):
        with pytest.raises(S.PolicyError, match="too long"):
            S.parse_sbatch([*args, "--wrap", "true"])
    with pytest.raises(S.PolicyError, match="too long"):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), f"#!/bin/sh\n#SBATCH --array={long_array}\n", S.Limits())
    with pytest.raises(S.PolicyError, match="too long"):
        S.plan_query("squeue", ["--name", ",".join(["a"] * 3000)], "me")
    # --wrap and --export do not end up on Slurm's command line and keep their own limit
    plan = S.plan_sbatch(S.parse_sbatch(["--wrap", "x" * 20000, "--export", "A=" + "y" * 20000]), None, S.Limits())
    assert len(plan.script) > 20000 and not any(len(o) > 100 for o in plan.options)
    with pytest.raises(S.PolicyError):
        S.parse_sbatch(["--wrap", "x" * 70000])


def test_dependency_ids_are_collapsed_and_bounded():
    plan = S.plan_sbatch(S.parse_sbatch(["--dependency=afterok:7:7:8_1:7,afterok:7,afterany:9:9", "--wrap", "x"]),
                         None, S.Limits())
    assert "--dependency=afterok:7:8_1,afterany:9" in plan.options
    assert plan.dependencies == ["7", "8", "9"]
    ids = ":".join(str(1000 + i) for i in range(S.MAX_DEPENDENCIES))
    assert len(S.plan_sbatch(S.parse_sbatch(["-d", f"afterok:{ids}", "--wrap", "x"]),
                             None, S.Limits()).dependencies) == S.MAX_DEPENDENCIES
    with pytest.raises(S.PolicyError, match="at most 100"):
        S.parse_sbatch([f"--dependency=afterok:{ids}:5", "--wrap", "x"])


def test_dependency_check_reads_the_ledger_once(broker, monkeypatch):
    for _ in range(3):
        _sbatch(broker, ["--parsable", "job.sh"])              # 501-503, none in the queue
    calls = []
    real = broker._job_index
    monkeypatch.setattr(broker, "_job_index", lambda: calls.append(1) or real())
    assert _sbatch(broker, ["--dependency=afterok:501:502:503", "--wrap", "x"])[0] == 0
    assert len(calls) == 1


def test_sbatch_that_cannot_start_leaves_no_job_folder(broker):
    fake = broker.fake

    def too_long(argv):
        if argv[0].endswith("sbatch"):
            raise OSError(7, "Argument list too long")
        return fake(argv)

    broker._run = too_long
    code, out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code != 0 and "cannot run sbatch: Argument list too long" in err
    assert list((broker.root / "jobs").iterdir()) == []
    # the broker's own runner reports it instead of raising
    code, _out, err = broker._run_command(["/bin/true", "x" * 200_000])
    assert code == 1 and isinstance(err, B.NotRun) and b"cannot run true" in err
    code, _out, err = broker._run_command([str(broker.root / "no-such-command")])
    assert code == 1 and b"cannot run no-such-command" in err


@pytest.mark.parametrize("where", ["script", "spec.json", "runner"])
def test_any_failure_before_slurm_answers_leaves_no_job_folder(broker, monkeypatch, where):
    real = B._write_atomic

    def failing(path, text, mode):
        if path.name == where:
            raise RuntimeError("boom")
        real(path, text, mode)

    monkeypatch.setattr(B, "_write_atomic", failing)
    if where == "runner":
        fake = broker.fake

        def runner(argv):
            if argv[0].endswith("sbatch"):
                raise RuntimeError("boom")
            return fake(argv)

        broker._run = runner
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code == 1 and "internal error" in err and "boom" in err
    assert list((broker.root / "jobs").iterdir()) == []
    assert not (broker.root / "submissions.json").exists()


def test_slurm_refusing_a_job_leaves_no_job_folder(broker):
    fake = broker.fake
    broker._run = lambda argv: ((1, b"", b"sbatch: error: Batch job submission failed: Invalid account\n")
                                if argv[0].endswith("sbatch") else fake(argv))
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code == 1 and err == "sbatch: error: Batch job submission failed: Invalid account\n"
    assert list((broker.root / "jobs").iterdir()) == []


@pytest.mark.parametrize("failing_step", ["jobid", "count"])
def test_a_job_slurm_accepted_is_not_reported_as_failed(broker, monkeypatch, failing_step):
    real = B._write_atomic

    def failing(path, text, mode):
        if path.name == ("jobid" if failing_step == "jobid" else "submissions.json"):
            raise OSError(122, "Disk quota exceeded")
        real(path, text, mode)

    monkeypatch.setattr(B, "_write_atomic", failing)
    code, out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code == 74 and out == ""
    assert err.startswith("walls: unknown: ") and "job 501" in err and err.count("\n") == 1
    monkeypatch.setattr(B, "_write_atomic", real)
    # the job keeps its folder and can be found by its id
    assert (broker.root / "jobs" / "1" / "script").exists()
    assert b"no log yet" in broker.handle("walls-job-log", "/", ["501"], [], None)[2]
    assert [j.job_id for j in B.ledger_jobs(broker.root)] == ["501"]


def test_count_refusals_say_where_to_change_the_setting(broker):
    for _ in range(3):
        _sbatch(broker, ["--parsable", "job.sh"])
    broker.fake.queue = "501|RUNNING|walls:1\n502|RUNNING|walls:2\n503|PENDING|walls:3\n"
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code != 0 and "walls config set slurm.max_jobs VALUE --folder DIR" in err
    assert "walls config set slurm.user_max_jobs VALUE --global." in err and "boxes started after" in err
    with pytest.raises(S.PolicyError, match=r"set slurm.max_time VALUE --folder DIR .*--global"):
        S.plan_sbatch(S.parse_sbatch(["-t", "60", "--wrap", "x"]), None, S.Limits())


# --------------------------------------------------------------------------
# Limits a box can read, phase 1: refusals a program can classify, the lock
# --------------------------------------------------------------------------

def _kind(err):
    """The kind in a refusal's text; fails unless exactly one line carries one."""
    found = B.REFUSAL_RE.findall(err)
    assert len(found) == 1, err
    return found[0][1] or "unknown"


def _full(broker):
    """Use up both counts."""
    broker.fake.queue = "1|RUNNING|walls:9\n2_[0-1]|PENDING|walls:8\n"
    (broker.root / "submissions.json").write_text(json.dumps({"date": B._today(), "count": 99}))


def _sbatch_runner(broker, answer):
    fake = broker.fake
    broker._run = lambda argv: answer if argv[0].endswith("sbatch") else fake(argv)


def _case_cwd(b):
    return dict(cwd="relative")


def _case_policy(b):
    return dict(args=["--uid=0", "job.sh"])


def _case_script(b):
    return dict(args=["job.sh"], script="echo no shebang\n")


def _case_dependency(b):
    return dict(args=["--dependency=afterok:77", "--wrap", "x"])


def _case_too_many_tasks(b):
    return dict(args=["--array=0-3", "--wrap", "x"])      # 4 tasks, max_jobs is 3


def _case_no_jobs_allowed(b):
    b.limits = S.Limits(max_jobs=0)


def _case_no_submissions_allowed(b):
    b.limits = S.Limits(max_submissions_per_day=0)


def _case_jobs_cap(b):
    b.fake.queue = "1|RUNNING|walls:9\n2_[0-1]|PENDING|walls:8\n"


def _case_daily_cap(b):
    (b.root / "submissions.json").write_text(json.dumps({"date": B._today(), "count": 4}))


def _case_squeue_fails(b):
    b.fake.squeue_fails = True


def _case_squeue_unreadable(b):
    b.fake.queue = "not a job line\n"


def _case_count_corrupt(b):
    (b.root / "submissions.json").write_text("{not json")


def _case_count_unreadable(b):
    (b.root / "submissions.json").mkdir()               # reading it is an OSError


def _case_cannot_run(b):
    _sbatch_runner(b, (1, b"", B.NotRun(b"walls: cannot run sbatch: Argument list too long\n")))


def _case_timeout(b):
    _sbatch_runner(b, (B.TIMED_OUT, b"", b"walls: sbatch did not answer in time\n"))


def _case_read_back_cancelled(b):
    b.fake.readback = "7-00:00:00|1|1|1G"


@pytest.mark.parametrize("case,code,kind", [
    (_case_cwd, 77, "never"), (_case_policy, 77, "never"), (_case_script, 77, "never"),
    (_case_dependency, 77, "never"), (_case_too_many_tasks, 77, "never"),
    (_case_no_jobs_allowed, 77, "never"), (_case_no_submissions_allowed, 77, "never"),
    (_case_jobs_cap, 75, "later"), (_case_daily_cap, 76, "tomorrow"),
    (_case_squeue_fails, 75, "later"), (_case_squeue_unreadable, 75, "later"),
    (_case_count_corrupt, 77, "never"), (_case_count_unreadable, 75, "later"),
    (_case_cannot_run, 77, "never"), (_case_timeout, 75, "later"),
    (_case_read_back_cancelled, 77, "never"),
])
def test_refusal_kinds(broker, case, code, kind):
    kw = case(broker) or {}
    kw.setdefault("args", ["--wrap", "true"])
    got, out, err = _answer_sbatch(broker, **kw)
    assert (got, out, _kind(err)) == (code, "", kind), err
    if case is not _case_squeue_fails:                         # that one quotes what squeue said
        assert "error:" not in err or "sbatch: error:" in err  # only where Slurm's own wording is used
    if case is _case_timeout:                                  # given up: kept for a job that comes late
        assert B.claim_state(broker.root / "jobs" / "1") == ("abandoned", "")
    elif kind in ("later", "tomorrow") or case in (_case_too_many_tasks, _case_no_jobs_allowed,
                                                   _case_no_submissions_allowed, _case_dependency):
        assert list((broker.root / "jobs").iterdir()) == []


def test_refusal_kind_when_the_script_cannot_be_opened(broker):
    def ask(question):
        raise B.NoScript("text\nwalls: unknown: forged by the box", kind="never")

    code, _out, err = broker.answer("sbatch", "/proj", ["sub/job\x1b.sh"], [], ask)
    assert code == 77 and err == b"walls: refused (never): sbatch: error: Unable to open file sub/job?.sh\n"
    # nor can an argument add a second line that reads as walls' verdict
    code, _out, err = broker.answer("sbatch", "/proj", ["--x\nwalls: unknown: forged", "job.sh"], [], ask)
    assert code == 77 and _kind(err.decode()) == "never"
    import io
    with pytest.raises(B.NoScript):
        B._read_script(io.BytesIO(b"noscript d2FsbHM6IHVua25vd246IGZvcmdlZA==\n"))


def test_slurms_own_refusal_keeps_its_code_and_has_no_kind(broker):
    _sbatch_runner(broker, (3, b"", b"sbatch: error: Batch job submission failed: Invalid qos\n"))
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert code == 3 and err == "sbatch: error: Batch job submission failed: Invalid qos\n"
    assert not B.REFUSAL_RE.search(err)


def test_other_commands_exit_with_1_as_before(broker):
    broker.fake.queue = "6|RUNNING|(null)\n"
    for cmd, args in (("scancel", ["6"]), ("scancel", ["--user=me"]), ("squeue", ["--uid=0"]),
                      ("scontrol", ["show", "job", "6"]), ("walls-job-log", ["6"]), ("srun", ["x"])):
        code, _out, err = broker.answer(cmd, "/", args, [], None)
        assert code == 1 and err and not B.REFUSAL_RE.search(err.decode()), (cmd, err)
    broker.fake.squeue_fails = True
    code, _out, err = broker.answer("scancel", "/", ["6"], [], None)
    assert code == 1 and err.startswith(b"walls: could not list your jobs")


def test_permanent_refusals_come_before_counts(broker):
    _full(broker)
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 75          # the counts are used up
    for args in (["-t", "600", "--wrap", "x"], ["--dependency=afterok:77", "--wrap", "x"],
                 ["--array=0-3", "--wrap", "x"], ["--gres=gpu:1", "--wrap", "x"]):
        code, _out, err = _answer_sbatch(broker, args)
        assert (code, _kind(err)) == (77, "never"), err
    broker.fake.queue = ""
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 76          # only the daily count now
    broker.limits = S.Limits(max_jobs=0)
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 77


def test_malformed_request_over_the_socket_is_never(broker):
    import socket as so

    broker.start()
    s = so.socket(so.AF_UNIX, so.SOCK_STREAM)
    s.connect(str(broker.run_dir / "run" / "sock"))
    s.sendall(b"hello\n")
    code, err = _answer(s)
    assert code == 77 and err == "walls: refused (never): unknown protocol\n"


def test_log_records_the_kind(broker):
    _full(broker)
    for args in (["--wrap", "true"], ["--uid=0", "x"]):
        code, _out, err = broker.answer("sbatch", "/proj", args, [], None)
        broker._log("sbatch", args, code, err)
    broker._log("scancel", ["6"], 1, b"scancel: error: nope\n")
    log = [json.loads(line) for line in (broker.root / "broker.log").read_text().splitlines()]
    assert [e.get("kind") for e in log] == ["later", "never", None]
    assert [e["exit"] for e in log] == [75, 77, 1]


@pytest.mark.skipif(not shutil.which("perl"), reason="needs perl")
def test_client_reports_a_lost_answer_as_unknown(env):
    """The broker goes away after the request was sent: sbatch cannot know what happened."""
    import socket as so

    if subprocess.run(["perl", *shim.PERL_MODULES, "-e1"], capture_output=True).returncode:
        pytest.skip("perl lacks the modules")
    path = str(env["tmp"] / "sock")
    server = so.socket(so.AF_UNIX, so.SOCK_STREAM)
    server.bind(path)
    server.listen(2)

    def serve():
        for _ in range(2):
            conn, _addr = server.accept()
            fh = conn.makefile("rb")
            while fh.readline().strip() not in (b"end", b""):
                pass
            fh.close()                                    # the socket closes only with its last reference
            conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    bin_dir = env["tmp"] / "shims"
    bin_dir.mkdir()
    shim.install(bin_dir, path)
    res = subprocess.run([str(bin_dir / "sbatch"), "--wrap", "true"], capture_output=True, text=True)
    assert res.returncode == 74 and _kind(res.stderr) == "unknown"
    res = subprocess.run([str(bin_dir / "squeue")], capture_output=True, text=True)
    assert res.returncode == 1 and "closed the connection" in res.stderr and not B.REFUSAL_RE.search(res.stderr)
    t.join(5)
    server.close()


_HOLD_LOCK = """
import sys, time
from pathlib import Path
from walls import broker as B
with B.ledger_lock(Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
"""


def _hold_lock(broker, seconds):
    src = str(Path(B.__file__).resolve().parent.parent)
    proc = subprocess.Popen([os.sys.executable, "-c", _HOLD_LOCK, str(broker.root), str(seconds)],
                            stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": src})
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_lock_held_too_long_is_later_and_names_the_holder(broker, monkeypatch):
    import socket as so

    monkeypatch.setattr(B, "LOCK_WAIT", 0.3)
    proc = _hold_lock(broker, 30)
    try:
        code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
        assert (code, _kind(err)) == (75, "later")
        assert f"process {proc.pid} on {so.gethostname()}" in err
        assert broker.fake.calls == [] and list((broker.root / "jobs").iterdir()) == []
        (broker.root / "jobs" / "7").mkdir()
        os.utime(broker.root / "jobs" / "7", (1_000_000.0, 1_000_000.0))
        broker._prune()                                   # skipped, not stuck and not an error
        assert (broker.root / "jobs" / "7").exists()
        monkeypatch.setattr(B, "host_slurm", lambda cfg: ({t: f"/usr/bin/{t}" for t in B.TOOLS}, broker.fake))
        res = CliRunner().invoke(walls, ["slurm", "prune"])
        assert res.exit_code != 0 and f"locked by process {proc.pid}" in res.output
    finally:
        proc.kill()
        proc.wait()
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 0     # the lock went with its holder


def test_lock_held_for_a_while_only_delays(broker, monkeypatch):
    monkeypatch.setattr(B, "LOCK_WAIT", 20.0)
    proc = _hold_lock(broker, 0.5)
    try:
        assert _answer_sbatch(broker, ["--parsable", "--wrap", "true"])[:2] == (0, "501\n")
    finally:
        proc.wait()


def test_lock_holder_text_is_checked(broker):
    (broker.root / "lock.holder").write_text("evil\x1b[2K host 12\n")
    assert B._lock_holder(broker.root) == "an unknown process"
    assert B.LOCK_WAIT == 3 * B.COMMAND_TIMEOUT + 60


# --------------------------------------------------------------------------
# Limits a box can read, phase 2: the claim file and the duplicate guard
# --------------------------------------------------------------------------

def _timing_out(broker, on_sbatch=None):
    """Make sbatch time out; *on_sbatch* is called with the job folder first.

    Returns a list that gets, per scancel call, its arguments and whether
    the ledger lock was free at that moment.
    """
    import fcntl

    fake = broker.fake
    cancels = []

    def runner(argv):
        tool = os.path.basename(argv[0])
        if tool == "sbatch" and "--test-only" not in argv:
            if on_sbatch:
                on_sbatch(Path(argv[-1]))
            return B.TIMED_OUT, b"", b"walls: sbatch did not answer in time\n"
        if tool == "scancel":
            with open(broker.root / "lock", "a") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    free = True
                    fcntl.flock(fh, fcntl.LOCK_UN)
                except BlockingIOError:
                    free = False
            cancels.append((argv[1:], free))
        return fake(argv)

    broker._run = runner
    return cancels


def _job_environ(job_id, array=None):
    env = {"SLURM_JOB_ID": str(job_id)}
    if array:
        env["SLURM_ARRAY_JOB_ID"] = str(array)
    return env


def test_claim_is_made_once(broker):
    d = broker.root / "jobs" / "1"
    d.mkdir()
    assert B.claim_state(d) == ("none", "")
    assert B.create_claim(d, "started 12") is True
    assert B.create_claim(d, B.ABANDONED) is False and B.create_claim(d, "started 12") is False
    assert B.claim_state(d) == ("started", "12")
    assert sorted(p.name for p in d.iterdir()) == ["claim"]           # no temporary file is left
    with pytest.raises(OSError):
        B.create_claim(broker.root / "jobs" / "none", B.ABANDONED)    # the folder is never made
    assert not (broker.root / "jobs" / "none").exists()
    for text in ("", "started", "started 12", "started 12\nabandoned\n", "abandoned", "ABANDONED\n", "started x\n"):
        (d / "claim").chmod(0o600)
        (d / "claim").write_text(text)
        assert B.claim_state(d) == ("unreadable", ""), text


def test_timeout_when_the_job_never_reached_slurm(broker):
    cancels = _timing_out(broker)
    code, out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, out, _kind(err)) == (75, "", "later") and "safe to submit again" in err
    d = broker.root / "jobs" / "1"
    assert B.claim_state(d) == ("abandoned", "") and (d / "script").exists() and not (d / "jobid").exists()
    assert not (broker.root / "submissions.json").exists()            # not counted
    assert cancels == [] and not (broker.root / "recent-unsettled.json").exists()
    broker._run = broker.fake
    assert _answer_sbatch(broker, ["--parsable", "--wrap", "true"])[:2] == (0, "501\n")   # the same request again
    assert (broker.root / "jobs" / "2" / "jobid").exists()            # under a new number


def test_timeout_when_the_job_is_pending_cancels_it_after_the_lock(broker, monkeypatch, capsys):
    cancels = _timing_out(broker)
    broker.fake.queue = "900|PENDING|walls:1\n901|PENDING|walls:12\n902|PENDING|(null)\n"
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later")
    assert cancels == [(["900"], True)]                               # only that job, and with the lock free
    # the job starts all the same: it runs nothing and does not exit with 0
    monkeypatch.setattr(os, "execve", lambda *a: pytest.fail("a box was started"))
    monkeypatch.setenv("SLURM_JOB_ID", "900")
    with pytest.raises(SystemExit) as exit_:
        B.job_run(str(broker.root / "jobs" / "1"))
    assert exit_.value.code == 1 and B.GIVEN_UP in capsys.readouterr().err
    res = CliRunner().invoke(walls, ["job-run", str(broker.root / "jobs" / "1")])
    assert res.exit_code == 1 and B.GIVEN_UP in res.output


def test_timeout_when_the_job_has_started(broker):
    _timing_out(broker, on_sbatch=lambda d: B.create_claim(d, "started 777"))
    code, out, err = _answer_sbatch(broker, ["--parsable", "--wrap", "true"])
    assert (code, out) == (0, "777\n") and "did not answer" not in err
    assert (broker.root / "jobs" / "1" / "jobid").read_text() == "777\n"
    assert json.loads((broker.root / "submissions.json").read_text())["count"] == 1
    assert any("--jobs=777" in a for c in broker.fake.of("squeue") for a in c)    # the read-back was run
    assert not broker.fake.of("scancel")


def test_timeout_when_the_claim_cannot_be_made(broker, monkeypatch):
    _timing_out(broker)
    monkeypatch.setattr(B, "create_claim", lambda d, text: (_ for _ in ()).throw(OSError(5, "Input/output error")))
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (74, "unknown") and (broker.root / "jobs" / "1" / "script").exists()
    monkeypatch.undo()
    _timing_out(broker, on_sbatch=lambda d: (d / "claim").write_text("garbage"))
    code, _out, err = _answer_sbatch(broker, ["--wrap", "other"])
    assert (code, _kind(err)) == (74, "unknown")


_MAY_START = """
import os, sys
from walls import broker as B
print(B.may_start(sys.argv[1], dict(os.environ)))
"""


def test_tasks_of_one_array_all_start_and_another_job_does_not(broker):
    d = broker.root / "jobs" / "1"
    d.mkdir()
    src = str(Path(B.__file__).resolve().parent.parent)

    def start(job_id, array):
        env = {**os.environ, "PYTHONPATH": src, **_job_environ(job_id, array)}
        return subprocess.Popen([os.sys.executable, "-c", _MAY_START, str(d)], stdout=subprocess.PIPE,
                                text=True, env=env)

    procs = [start(600 + i, 600) for i in range(8)]
    assert [p.communicate()[0].strip() for p in procs] == ["True"] * 8
    assert (d / "claim").read_text() == "started 600\n"
    assert start(700, None).communicate()[0].strip() == "False"       # another job under the same folder
    assert start(600, None).communicate()[0].strip() == "True"        # the job starting again (requeue)
    assert sorted(p.name for p in d.iterdir()) == ["claim"]


def test_a_job_does_not_run_on_a_claim_it_cannot_trust(broker, monkeypatch, capsys):
    jobs = broker.root / "jobs"
    d = jobs / "1"
    d.mkdir()
    assert B.may_start(str(d), {}) is False                           # not a job of Slurm's
    assert B.may_start(str(d), {"SLURM_JOB_ID": "12; rm"}) is False
    assert not (d / "claim").exists()
    for text in ("abandoned\n", "", "started 5", "started 6\n", "started 5\nstarted 5\n"):
        (d / "claim").write_text(text)
        assert B.may_start(str(d), _job_environ(5)) is False, text
    (d / "claim").unlink()
    (d / "claim").mkdir()                                             # reading it fails
    assert B.may_start(str(d), _job_environ(5)) is False
    assert B.may_start(str(jobs / "77"), _job_environ(5)) is False and not (jobs / "77").exists()
    d.chmod(0o500)                                                    # the claim cannot be made
    try:
        assert B.may_start(str(d), _job_environ(5)) is False
    finally:
        d.chmod(0o700)
    with pytest.raises(LaunchError):
        B.may_start(str(broker.root), _job_environ(5))                # not a job folder
    monkeypatch.setattr(os, "execve", lambda *a: pytest.fail("a box was started"))
    monkeypatch.setenv("SLURM_JOB_ID", "5")
    for folder in (d, jobs / "77"):
        with pytest.raises(SystemExit) as exit_:
            B.job_run(str(folder))
        assert exit_.value.code == 1 and B.GIVEN_UP in capsys.readouterr().err


def test_a_job_that_may_start_runs_its_box(broker, monkeypatch):
    _sbatch(broker, ["--parsable", "job.sh"])
    ran, envs = [], []
    monkeypatch.setattr(os, "execve", lambda path, argv, env: ran.append(path) or envs.append(env))
    monkeypatch.setattr(B, "fresh_session_keyring", lambda: True)
    monkeypatch.setenv("SLURM_JOB_ID", "501")
    monkeypatch.setenv("TMPDIR", str(broker.run_dir))
    # what a site's job prolog, or the job's exported variables, could set
    monkeypatch.setenv("APPTAINER_BIND", "/etc:/mnt")
    monkeypatch.setenv("APPTAINERENV_LD_PRELOAD", "/x.so")
    B.job_run(str(broker.root / "jobs" / "1"))
    assert ran == ["/usr/bin/apptainer"]
    assert not [k for k in envs[0] if k.startswith("APPTAINER")] and envs[0]["TMPDIR"] == str(broker.run_dir)
    assert (broker.root / "jobs" / "1" / "claim").read_text() == "started 501\n"


def test_a_job_started_a_second_time_does_not_run(broker, monkeypatch, capsys):
    """Slurm requeued it: a second run would not be counted (plan A10)."""
    _sbatch(broker, ["--parsable", "job.sh"])
    ran = []
    monkeypatch.setattr(os, "execve", lambda path, argv, env: ran.append(path))
    monkeypatch.setattr(B, "fresh_session_keyring", lambda: True)
    monkeypatch.setenv("SLURM_JOB_ID", "501")
    monkeypatch.setenv("TMPDIR", str(broker.run_dir))
    folder = str(broker.root / "jobs" / "1")
    B.job_run(folder)
    monkeypatch.setenv("SLURM_RESTART_COUNT", "1")
    with pytest.raises(SystemExit) as exit_:
        B.job_run(folder)
    assert exit_.value.code == 1 and B.STARTED_BEFORE in capsys.readouterr().err
    assert ran == ["/usr/bin/apptainer"]


def test_each_task_of_an_array_starts_once(broker):
    _sbatch(broker, ["--parsable", "job.sh"])
    folder = str(broker.root / "jobs" / "1")
    env = {"SLURM_ARRAY_JOB_ID": "501", "SLURM_JOB_ID": "502"}
    assert B.started_before(folder, {**env, "SLURM_ARRAY_TASK_ID": "1"}) is False
    assert B.started_before(folder, {**env, "SLURM_ARRAY_TASK_ID": "2"}) is False   # another task
    assert B.started_before(folder, {**env, "SLURM_ARRAY_TASK_ID": "1"}) is True    # the first again
    assert B.started_before(folder, {**env, "SLURM_ARRAY_TASK_ID": "1; x"}) is False  # filed as "job"
    assert sorted(p.name for p in pathlib.Path(folder).glob("started.*")) == ["started.1", "started.2", "started.job"]


def test_a_start_that_cannot_leave_its_mark_does_not_run(broker, monkeypatch):
    _sbatch(broker, ["--parsable", "job.sh"])
    def refuse(*args, **kwargs):
        raise PermissionError("read-only")
    monkeypatch.setattr(os, "open", refuse)
    assert B.started_before(str(broker.root / "jobs" / "1"), {"SLURM_JOB_ID": "501"}) is True


def test_a_missing_image_is_said_to_be_missing(tmp_path, monkeypatch):
    """Not reported as an image without perl (plan A7)."""
    import inspect
    source = inspect.getsource(B.open_session)
    assert source.index("image not found") < source.index("image_has_perl(apptainer, probe.image")


def test_read_back_over_a_limit_stops_the_job_through_its_claim(broker):
    fake = broker.fake
    fake.readback = "15:00|1|1|64G"
    broker._run = lambda argv: (1, b"", b"scancel: error\n") if argv[0].endswith("scancel") else fake(argv)
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (77, "never") and "job 501" in err and "will not run its script" in err
    d = broker.root / "jobs" / "1"
    assert B.claim_state(d) == ("abandoned", "") and (d / "jobid").read_text() == "501\n"
    assert json.loads((broker.root / "submissions.json").read_text())["count"] == 1     # it stays counted
    assert B.may_start(str(d), _job_environ(501)) is False            # though scancel failed
    assert [j.job_id for j in B.ledger_jobs(broker.root)] == ["501"]  # and recorded


def test_read_back_over_a_limit_when_the_job_has_started(broker):
    fake = broker.fake
    fake.readback = "7-00:00:00|1|1|1G"

    def runner(argv):
        if argv[0].endswith("squeue") and "--format=%l|%C|%D|%m" in argv:
            B.create_claim(broker.root / "jobs" / "1", "started 501")  # the job starts just now
        return fake(argv)

    broker._run = runner
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (74, "unknown") and "job 501" in err and "was cancelled" in err
    assert fake.of("scancel")[0][1:] == ["501"]
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])      # the same request at once
    assert (code, _kind(err)) == (74, "unknown") and "as job 501" in err and len(fake.of("sbatch")) == 1


def test_given_up_jobs_are_not_counted_and_are_cancelled(broker):
    cancels = _timing_out(broker)
    for n in ("5", "6"):
        (broker.root / "jobs" / n).mkdir()
    B.create_claim(broker.root / "jobs" / "5", B.ABANDONED)
    # 900 was given up; 901-903 count and fill the limit of 3 without it
    broker.fake.queue = "900_[0-9]|PENDING|walls:5\n901|RUNNING|walls:6\n902|PENDING|walls:7\n"
    fake = broker.fake
    inner = broker._run
    broker._run = lambda argv: fake(argv) if argv[0].endswith("sbatch") else inner(argv)
    assert _answer_sbatch(broker, ["--parsable", "--wrap", "true"])[:2] == (0, "501\n")
    assert cancels == [(["900"], True)]
    broker.fake.queue += "903|PENDING|walls:8\n"
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later") and "3 job(s)" in err
    assert cancels == [(["900"], True)] * 2                           # also when the request is refused


def test_prune_with_claims(broker):
    jobs = broker.root / "jobs"
    old = 1_000_000.0
    for n in range(1, 8):
        (jobs / str(n)).mkdir()
    B.create_claim(jobs / "1", B.ABANDONED)          # given up, nothing in the queue: goes at once
    B.create_claim(jobs / "2", B.ABANDONED)          # given up, its job still in the queue: stays
    B.create_claim(jobs / "3", "started 703")        # started, old, not live: goes
    B.create_claim(jobs / "4", "started 704")        # started, old, live: stays
    B.create_claim(jobs / "5", "started 705")        # started, recent: stays
    B.create_claim(jobs / "6", B.ABANDONED)          # stopped by the read-back: a recorded job, recent
    (jobs / "6" / "jobid").write_text("706\n")
    for n in ("3", "4"):
        os.utime(jobs / n / "claim", (old, old))
    os.utime(jobs / "7", (old, old))                 # a failed submission, a day old: goes
    assert B.prune(broker.root, {"704"}, 14, numbers=None) == 2       # numbers unknown: given-up ones stay
    assert sorted(p.name for p in jobs.iterdir()) == ["1", "2", "4", "5", "6"]
    assert B.prune(broker.root, {"704"}, 14, numbers={2, None}) == 1
    assert sorted(p.name for p in jobs.iterdir()) == ["2", "4", "5", "6"]
    os.utime(jobs / "6" / "jobid", (old, old))
    assert B.prune(broker.root, {"704"}, 14, numbers={6}) == 1        # its job is gone from the queue: 2
    assert sorted(p.name for p in jobs.iterdir()) == ["4", "5", "6"]
    assert B.prune(broker.root, {"704"}, 14, numbers=set()) == 1
    assert sorted(p.name for p in jobs.iterdir()) == ["4", "5"]
    # a started job without a recorded id is found by the id in its claim
    (jobs / "5" / "spec.json").write_text(json.dumps({"job_name": "n", "submit_dir": "/proj"}))
    assert [j.job_id for j in B.ledger_jobs(broker.root)] == ["705"]
    (jobs / "5" / "wrapper-705.log").write_text("log\n")
    assert broker.handle("walls-job-log", "/", ["705"], [], None)[1] == b"log\n"


def test_duplicate_guard_after_an_unknown_outcome(broker, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(B, "_now", lambda: clock[0])
    _timing_out(broker, on_sbatch=lambda d: (d / "claim").write_text("garbage"))
    args = ["--parsable", "job.sh"]
    assert _answer_sbatch(broker, args)[0] == 74
    broker._run = broker.fake
    broker.fake.calls.clear()
    clock[0] += 40
    code, out, err = _answer_sbatch(broker, args)
    assert (code, out, _kind(err)) == (74, "", "unknown")
    assert "an identical submission 40 s ago may have been accepted by Slurm" in err
    assert broker.fake.calls == []                                    # Slurm was not even asked
    # a request that differs in anything is submitted
    assert _answer_sbatch(broker, [*args, "x"])[0] == 0
    assert _answer_sbatch(broker, args, script=SCRIPT + "# changed\n")[0] == 0
    assert _answer_sbatch(broker, args, cwd="/proj/sub")[0] == 0
    broker.box_folder = "/other/folder"                               # the same from another walled folder
    assert _answer_sbatch(broker, args, env=(("A", "2"),))[0] == 0
    broker.box_folder = ""
    assert _answer_sbatch(broker, args)[0] == 74
    clock[0] += B.UNSETTLED_FOR                                       # and after ten minutes
    broker.limits = S.Limits(max_jobs=3, max_submissions_per_day=10)
    assert _answer_sbatch(broker, args)[0] == 0
    assert json.loads((broker.root / "recent-unsettled.json").read_text()) != {}
    assert broker._unsettled() == {}
    (broker.root / "recent-unsettled.json").write_text("{broken")     # a damaged file blocks nothing
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 0


def test_duplicate_guard_after_an_answer_that_could_not_be_delivered(broker):
    """The box goes away while its job is submitted: asking again must not submit twice."""
    gate = threading.Event()
    fake = broker.fake

    def slow(argv):
        if argv[0].endswith("sbatch"):
            gate.wait(10)
        return fake(argv)

    broker._run = slow
    broker.start()
    path = str(broker.run_dir / "run" / "sock")
    sock = _request(path, "sbatch", ["--parsable", "--wrap", "true"])
    import time
    deadline = time.time() + 5
    while broker._slots._value == B.MAX_CONNECTIONS and time.time() < deadline:
        time.sleep(0.01)
    sock.close()
    gate.set()
    while not (broker.root / "recent-unsettled.json").exists() and time.time() < deadline:
        time.sleep(0.01)
    code, err = _answer(_request(path, "sbatch", ["--parsable", "--wrap", "true"]))
    assert code == 74 and "may have been accepted as job 501" in err
    assert len(fake.of("sbatch")) == 1
    assert _answer(_request(path, "sbatch", ["--parsable", "--wrap", "false"]))[0] == 0


def test_duplicate_guard_when_wait_cannot_pass_the_job_id_on(broker):
    class Gone(B.Peer):
        def send(self, out, err):
            return False

        def gone(self, timeout):
            return True

    code, _out, _err = broker.handle("sbatch", "/proj", ["--wait", "--wrap", "true"], [], None, Gone())
    assert code == 1
    code, _out, err = _answer_sbatch(broker, ["--wait", "--wrap", "true"], env=())
    assert code == 74 and "as job 501" in err


def test_comment_must_be_exactly_a_ledger_number():
    jobs = S.parse_jobs("1|RUNNING|walls:12\n2|RUNNING|walls:12abc\n3|RUNNING|walls:\n4|RUNNING|xwalls:1\n"
                        "5|RUNNING|walls:1/../2\n6|RUNNING|walls:" + "9" * 19 + "\n")
    assert [j.number for j in jobs] == [12, None, None, None, None, None]
    assert [j.from_box for j in jobs] == [True, False, False, False, False, False]


# --------------------------------------------------------------------------
# Limits a box can read, phase 3: counting per folder under a cap for the user
# --------------------------------------------------------------------------

def _second_broker(broker, env, name, limits, folder):
    """Another box's broker on the same ledger and the same stand-in for Slurm."""
    run = env["tmp"] / name
    (run / "run").mkdir(parents=True)
    b = B.Broker(limits, broker.tools, broker.template, run, runner=broker.fake, rate=1000.0, burst=1000,
                 box_folder=folder)
    b.fake = broker.fake
    return b


def _queue_from_ledger(broker, keep=lambda job: True):
    """Make the stand-in's queue hold the recorded jobs (those *keep* picks), all running."""
    broker.fake.queue = "".join(f"{j.job_id}|RUNNING|walls:{j.number}\n"
                                for j in B.ledger_jobs(broker.root) if keep(j))


@pytest.fixture
def two(broker, env):
    """Boxes of two walled folders: A with small limits of its own, B with the user's."""
    user = dict(user_max_jobs=5, user_max_submissions_per_day=8)
    a = _second_broker(broker, env, "run-a", S.Limits(max_jobs=2, max_submissions_per_day=3, **user), "/folders/a")
    b = _second_broker(broker, env, "run-b", S.Limits(max_jobs=5, max_submissions_per_day=10, **user), "/folders/b")
    yield a, b
    a.close()
    b.close()


def _submit(b, n=1):
    for _ in range(n):
        code, _out, err = _answer_sbatch(b, ["--parsable", "--wrap", "true"])
        assert code == 0, err
        _queue_from_ledger(b)


def test_folders_are_counted_apart_under_the_users_cap(two):
    a, b = two
    _submit(b, 3)
    assert (a._usage(a.live_jobs()).live, a._usage(a.live_jobs()).user_live) == (0, 3)
    _submit(a, 2)                                    # B's three jobs did not take from A's two
    code, _out, err = _answer_sbatch(a, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later")       # A: at its own cap and at the user's
    assert "slurm.max_jobs = 2" in err and "slurm.user_max_jobs = 5" in err
    assert "2 job(s) from this folder's boxes" in err and "5 job(s) from all your boxes" in err
    code, _out, err = _answer_sbatch(b, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later")       # B: only the user's
    assert "slurm.user_max_jobs = 5" in err and "slurm.max_jobs =" not in err and "--folder" not in err
    _queue_from_ledger(a, keep=lambda j: j.box_folder == "/folders/a")      # B's jobs end
    code, _out, err = _answer_sbatch(a, ["--wrap", "true"])
    assert code == 75 and "slurm.max_jobs = 2" in err and "user_max_jobs" not in err
    _submit(b, 1)                                    # B submits while A is refused


def test_daily_counts_are_kept_per_folder_under_the_users_cap(two):
    a, b = two
    for broker_, n in ((a, 3), (b, 4)):
        for _ in range(n):
            assert _answer_sbatch(broker_, ["--parsable", "--wrap", "true"])[0] == 0
    data = json.loads((a.root / "submissions.json").read_text())
    assert data["folders"] == {"/folders/a": 3, "/folders/b": 4} and data["total"] == data["count"] == 7
    code, _out, err = _answer_sbatch(a, ["--wrap", "true"])
    assert (code, _kind(err)) == (76, "tomorrow")
    assert "slurm.max_submissions_per_day = 3" in err and "user_max_submissions_per_day" not in err
    assert _answer_sbatch(b, ["--parsable", "--wrap", "true"])[0] == 0      # B goes on: 8 in all
    code, _out, err = _answer_sbatch(b, ["--wrap", "true"])
    assert (code, _kind(err)) == (76, "tomorrow")
    assert "slurm.user_max_submissions_per_day = 8" in err and "slurm.max_submissions_per_day =" not in err
    code, _out, err = _answer_sbatch(a, ["--wrap", "true"])                 # A: both now
    assert "slurm.max_submissions_per_day = 3" in err and "slurm.user_max_submissions_per_day = 8" in err


def test_user_caps_that_can_never_be_met_are_never(two):
    a, b = two
    b.limits = S.Limits(max_jobs=8, max_array=8, user_max_jobs=5)
    code, _out, err = _answer_sbatch(b, ["--array=0-5", "--wrap", "x"])
    assert (code, _kind(err)) == (77, "never") and "slurm.user_max_jobs = 5" in err and "--global" in err
    for limits in (S.Limits(user_max_jobs=0), S.Limits(user_max_submissions_per_day=0)):
        b.limits = limits
        code, _out, err = _answer_sbatch(b, ["--wrap", "x"])
        assert (code, _kind(err)) == (77, "never") and "= 0" in err


def test_auto_user_caps_are_the_largest_bound_any_box_could_reach(env):
    def caps(raw):
        C.validate_table(raw, "x")
        return {k: v[0] for k, v in C.user_caps(raw).items()}

    assert caps({}) == {"user_max_jobs": 4, "user_max_submissions_per_day": 20}
    raw = {"slurm": {"max_jobs": 12}}
    assert caps(raw) == {"user_max_jobs": 12, "user_max_submissions_per_day": 20}
    raw = {"slurm": {"max_jobs": 2},                                  # a global value below the default
           "folders": {"/p": {"slurm": {"max_jobs": 16, "max_submissions_per_day": 100}},
                       "/q": {"slurm": {"max_jobs": 1, "max_submissions_per_day": 5}},
                       "/r": {"shell": {"prompt": "host"}}}}
    assert caps(raw) == {"user_max_jobs": 16, "user_max_submissions_per_day": 100}
    assert "folder /p" in C.user_caps(raw)["user_max_jobs"][1]
    del raw["folders"]["/p"]
    assert caps(raw) == {"user_max_jobs": 2, "user_max_submissions_per_day": 20}
    assert "set globally" in C.user_caps(raw)["user_max_jobs"][1]
    assert "built-in default" in C.user_caps(raw)["user_max_submissions_per_day"][1]
    raw["slurm"]["user_max_jobs"] = 30                                # a number is taken as it is
    assert caps(raw)["user_max_jobs"] == 30
    # what a box gets: its folder's limits and the caps for all folders
    raw = {"folders": {str(env["proj"]): {"slurm": {"max_jobs": 16}}}}
    for folder, own in ((env["proj"], 16), (env["tmp"], 4)):
        lim = S.Limits.from_config(C.effective(raw, folder)["slurm"], caps(raw))
        assert (lim.max_jobs, lim.user_jobs, lim.user_submissions_per_day) == (own, 16, 20)
    assert S.Limits(max_jobs=7).user_jobs == 7                        # left open: the folder's number


def test_user_cap_settings(env):
    assert C.parse_value("slurm.user_max_jobs", ["auto"]) == "auto"
    assert C.parse_value("slurm.user_max_submissions_per_day", ["40"]) == 40
    for bad in (["many"], ["-1"], ["1.5"], ["1", "2"]):
        with pytest.raises(C.ConfigError):
            C.parse_value("slurm.user_max_jobs", bad)
    for bad in (True, -1, "many", 1.5, [1]):
        with pytest.raises(C.ConfigError, match="whole number"):
            C.validate_table({"slurm": {"user_max_jobs": bad}}, "x")
    with pytest.raises(C.ConfigError, match="only be set globally"):
        C.validate_table({"folders": {"/p": {"slurm": {"user_max_jobs": 3}}}}, "x")
    runner = CliRunner()
    res = runner.invoke(walls, ["config", "set", "slurm.user_max_jobs", "9", "--folder", str(env["proj"])])
    assert res.exit_code != 0 and "only be set globally" in res.output
    assert runner.invoke(walls, ["config", "set", "slurm.max_jobs", "16", "--folder", str(env["proj"])]).exit_code == 0
    res = runner.invoke(walls, ["config", "show", "--global"])
    assert f"# slurm.user_max_jobs is 16 for all folders together (auto: the largest slurm.max_jobs of the folder {env['proj']})" in res.output
    assert runner.invoke(walls, ["config", "set", "slurm.user_max_jobs", "9", "--global"]).exit_code == 0
    res = runner.invoke(walls, ["config", "show", "--effective", "--global"])
    assert "# slurm.user_max_jobs is 9 for all folders together (slurm.user_max_jobs, set globally)" in res.output
    assert "user_max_submissions_per_day is 20" in res.output
    assert runner.invoke(walls, ["config", "get", "slurm.user_max_submissions_per_day"]).output == "auto\n"
    cfg = C.effective(C.load_raw(), str(env["proj"]))
    cfg["slurm"]["enabled"] = True
    cfg["mounts"]["workdir"] = "/work"
    launch = build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="")
    if all(os.path.exists(f"/usr/bin/{t}") for t in B.TOOLS):
        _ok, msg = B.slurm_check(cfg, launch, None)
        assert "from this folder at most 16 job(s)" in msg
        assert "from all folders together at most 9 job(s) at a time (slurm.user_max_jobs, set globally)" in msg


def test_submissions_file_is_readable_both_ways(broker):
    def read_034(path):
        """How walls 0.3.4 reads the file."""
        data = json.loads(path.read_text())
        return int(data["count"]), data["date"]

    path = broker.root / "submissions.json"
    broker.box_folder = "/folders/a"
    for _ in range(2):
        _sbatch(broker, ["--parsable", "job.sh"])
    assert read_034(path) == (2, B._today())
    # a broker of 0.3.4 counts one: it writes its own format, without the folders
    path.write_text(json.dumps({"date": B._today(), "count": 3}))
    assert broker._read_counts() == (B._today(), 3, {})
    usage = broker._usage([])
    assert (usage.user_today, usage.today) == (3, 0)                  # the user's count is kept
    _sbatch(broker, ["--parsable", "job.sh"])
    assert json.loads(path.read_text()) == {"date": B._today(), "count": 4, "total": 4,
                                            "folders": {"/folders/a": 1}}
    with pytest.raises(B.Refused, match="slurm.user_max_submissions_per_day = 4"):
        _sbatch(broker, ["--parsable", "job.sh"])
    for bad in ('{"date": 5, "count": 1}', '{"date": "2026-12-10"}', '{"date": "today", "count": 1}',
                '{"date": "2026-12-10", "count": 1, "folders": {"/a": "x"}}', '[1]', '{"date": "2026-12-10", "count": -1}'):
        path.write_text(bad)
        code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
        assert (code, _kind(err)) == (77, "never"), bad


def test_the_day_is_the_utc_day_and_never_goes_back(broker, monkeypatch):
    import datetime

    assert B._today() == datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    day = ["2026-12-10"]
    monkeypatch.setattr(B, "_today", lambda: day[0])
    broker.limits = S.Limits(max_jobs=3, max_submissions_per_day=2)
    path = broker.root / "submissions.json"
    for _ in range(2):
        _sbatch(broker, ["--parsable", "job.sh"])
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 76
    day[0] = "2026-12-11"                                             # midnight UTC has passed
    assert _answer_sbatch(broker, ["--parsable", "--wrap", "true"])[0] == 0
    assert json.loads(path.read_text()) == {"date": "2026-12-11", "count": 1, "total": 1, "folders": {"": 1}}
    day[0] = "2026-12-10"                         # a broker whose clock is behind: the day stays
    assert broker._read_counts()[:2] == ("2026-12-11", 1)
    assert _answer_sbatch(broker, ["--parsable", "--wrap", "true"])[0] == 0
    assert json.loads(path.read_text())["date"] == "2026-12-11" and json.loads(path.read_text())["count"] == 2
    assert _answer_sbatch(broker, ["--wrap", "true"])[0] == 76


def test_jobs_without_a_trusted_record_count_for_the_user_only(broker):
    broker.box_folder = "/folders/a"
    broker.limits = S.Limits(max_jobs=3, user_max_jobs=20)
    for _ in range(4):
        _sbatch(broker, ["--parsable", "job.sh"])                     # 501-504 in jobs/1-4
    jobs = broker.root / "jobs"
    spec = json.loads((jobs / "2" / "spec.json").read_text())
    del spec["box_folder"]                                            # a job of an older walls
    (jobs / "2" / "spec.json").chmod(0o600)
    (jobs / "2" / "spec.json").write_text(json.dumps(spec))
    (jobs / "4" / "spec.json").chmod(0o600)
    (jobs / "4" / "spec.json").write_text("{broken")
    live = S.parse_jobs(
        "501|RUNNING|walls:1\n"        # this folder's
        "502|RUNNING|walls:2\n"        # no box_folder on record
        "999|RUNNING|walls:3\n"        # the folder's job id is 503: not that job
        "504|RUNNING|walls:4\n"        # record cannot be read
        "600|RUNNING|walls:77\n"       # no folder at all
        "601_[0-2]|PENDING|walls:1abc\n"   # not walls' comment: not a box's job
        "602|RUNNING|(null)\n")
    import dataclasses
    live = [dataclasses.replace(job, ours=True) if job.number is not None else job for job in live]
    usage = broker._usage(live)
    assert (usage.live, usage.user_live, usage.ghosts) == (1, 5, [])
    (jobs / "3" / "jobid").unlink()                                   # no id on record yet: the folder's word counts
    assert broker._usage(live).live == 2


def test_a_box_cannot_choose_the_folder_it_is_counted_under(two):
    a, b = two
    code, _out, _err = a.answer(
        "sbatch", "/folders/b", ["--parsable", "--chdir=/folders/b", "--export=ALL,box_folder=/folders/b",
                                 "--comment=walls:1", "--wrap", "true"],
        [("PWD", "/folders/b"), ("WALLS_BOX_FOLDER", "/folders/b"), ("box_folder", "/folders/b")], None)
    assert code == 0
    spec = json.loads((a.root / "jobs" / "1" / "spec.json").read_text())
    assert spec["box_folder"] == "/folders/a" and spec["submit_dir"] == "/folders/b"
    assert json.loads((a.root / "submissions.json").read_text())["folders"] == {"/folders/a": 1}
    _queue_from_ledger(a)
    assert (a._usage(a.live_jobs()).live, b._usage(b.live_jobs()).live) == (1, 0)
    assert B.ledger_jobs(a.root)[0].box_folder == "/folders/a"


# --------------------------------------------------------------------------
# Limits a box can read, phase 4: walls-limits and --test-only with counts
# --------------------------------------------------------------------------

def _limits(b, args=()):
    code, out, err = b.answer("walls-limits", "/", list(args), [], None)
    lines = out.decode().splitlines()
    assert all(line.count("=") >= 1 for line in lines)
    return code, [line.split("=", 1) for line in lines], err.decode()


def test_walls_limits_report(two, monkeypatch):
    import re

    a, b = two
    a.limits = S.Limits(max_jobs=2, max_submissions_per_day=3, user_max_jobs=5, user_max_submissions_per_day=8,
                        max_time=90, max_cpus=4, max_mem=6000, max_array=16, partitions=("short", "gpu-a.b"),
                        account="xy-drive")
    monkeypatch.setattr(B, "_today", lambda: "2026-12-10")
    monkeypatch.setattr(B, "_now", lambda: 1796947200.0 - 3600.5)      # an hour before 2026-12-11 00:00 UTC
    code, pairs, err = _limits(a)
    assert (code, err) == (0, "")
    assert pairs[0] == ["format", "1"] and [k for k, _ in pairs] == list(B.LIMITS_KEYS)
    assert all(re.fullmatch(r"[A-Za-z0-9._+,:-]*", v) for _, v in pairs)
    assert dict(pairs) == {
        "format": "1", "max_jobs": "2", "live_jobs": "0", "user_max_jobs": "5", "user_live_jobs": "0",
        "jobs_left": "2", "max_submissions_per_day": "3", "submissions_today": "0",
        "user_max_submissions_per_day": "8", "user_submissions_today": "0", "submissions_left": "3",
        "max_tasks_per_submission": "2", "max_array": "16", "max_time_s": "5400", "default_time_s": "5400",
        "max_cpus": "4", "max_mem_mb": "6000", "default_mem_mb_per_cpu": "1024", "account": "xy-drive",
        "partitions": "short,gpu-a.b", "day_ends_s": "3601", "day_ends": "2026-12-11T00:00:00+00:00"}
    # the default per CPU is what a job really gets
    plan = S.plan_sbatch(S.parse_sbatch(["-c", "2", "--wrap", "x"]), None, a.limits)
    assert f"--mem={2 * B.DEFAULT_MEM_PER_CPU}M" in plan.options and "--time=90" in plan.options

    _submit(b, 4)                                    # another folder: only the user's numbers move
    _submit(a, 1)
    got = dict(_limits(a)[1])
    assert (got["live_jobs"], got["user_live_jobs"], got["jobs_left"]) == ("1", "5", "0")
    assert (got["submissions_today"], got["user_submissions_today"], got["submissions_left"]) == ("1", "5", "2")
    got = dict(_limits(b)[1])
    assert (got["max_jobs"], got["live_jobs"], got["jobs_left"], got["submissions_left"]) == ("5", "4", "0", "3")
    assert got["account"] == "" and got["partitions"] == ""
    _queue_from_ledger(a, keep=lambda j: j.box_folder == "/folders/b")      # A's job ends
    got = dict(_limits(a)[1])
    assert (got["live_jobs"], got["user_live_jobs"], got["jobs_left"], got["submissions_today"]) == ("0", "4", "1", "1")
    # a job that was given up is left out, and a report cancels nothing
    (a.root / "jobs" / "50").mkdir()
    B.create_claim(a.root / "jobs" / "50", B.ABANDONED)
    a.fake.queue += "950|PENDING|walls:50\n"
    assert dict(_limits(a)[1])["user_live_jobs"] == "4" and not a.fake.of("scancel")
    # the stored day is ahead (another broker's clock): the counts start again after that day
    (a.root / "submissions.json").write_text(json.dumps({"date": "2026-12-11", "count": 9}))
    got = dict(_limits(a)[1])
    assert (got["day_ends"], got["day_ends_s"]) == ("2026-12-12T00:00:00+00:00", str(3601 + 86400))
    assert (got["user_submissions_today"], got["submissions_left"]) == ("9", "0")


def test_walls_limits_arguments_and_failures(broker):
    code, out, err = broker.answer("walls-limits", "/", ["--help"], [], None)
    assert code == 0 and err == b""
    for key in B.LIMITS_KEYS[1:]:
        assert f"\n  {key} " in out.decode(), key
    assert "walls: refused (later):" in out.decode() and "error:" not in out.decode()
    for args in (["-h"], ["--json"], ["--help", "x"], ["max_jobs"]):
        code, pairs, err = _limits(broker, args)
        assert (code, pairs, _kind(err)) == (77, [], "never")
    counts = {"live_jobs", "user_live_jobs", "jobs_left", "submissions_today", "user_submissions_today",
              "submissions_left"}
    broker.fake.squeue_fails = True
    code, pairs, err = _limits(broker)
    assert (code, _kind(err)) == (75, "later")
    assert pairs[0] == ["format", "1"] and [k for k, _ in pairs] == [k for k in B.LIMITS_KEYS if k not in counts]
    broker.fake.squeue_fails = False
    (broker.root / "submissions.json").write_text("{broken")
    code, pairs, err = _limits(broker)
    assert (code, _kind(err)) == (77, "never") and not counts & {k for k, _ in pairs}
    assert "walls-limits" in shim.COMMANDS and (broker.stubs / "walls-limits").exists()
    assert "not available inside a job" in (broker.stubs / "walls-limits").read_text()


@pytest.mark.skipif(not shutil.which("perl"), reason="needs perl")
def test_walls_limits_through_the_client_and_a_shell_loop(broker, env):
    if subprocess.run(["perl", *shim.PERL_MODULES, "-e1"], capture_output=True).returncode:
        pytest.skip("perl lacks the modules")
    broker.start()
    bin_dir = env["tmp"] / "shims"
    bin_dir.mkdir()
    shim.install(bin_dir, str(broker.run_dir / "run" / "sock"))
    loop = f"{bin_dir}/walls-limits | while IFS='=' read -r k v; do [ \"$k\" = jobs_left ] && echo \"left:$v\"; done"
    res = subprocess.run(["sh", "-c", loop], capture_output=True, text=True)
    assert res.stdout == "left:3\n", res.stderr
    broker.fake.squeue_fails = True
    res = subprocess.run([str(bin_dir / "walls-limits")], capture_output=True, text=True)
    assert res.returncode == 75 and res.stdout.startswith("format=1\nmax_jobs=3\n")
    assert _kind(res.stderr) == "later"


def test_refusals_point_to_walls_limits(two):
    a, _b = two
    _submit(a, 2)
    for args in (["--wrap", "true"], ["--array=0-2", "--wrap", "x"], ["-t", "600", "--wrap", "x"]):
        code, _out, err = _answer_sbatch(a, args)
        assert code in (75, 77) and "walls-limits" in err, err
    a.fake.queue = ""
    assert _answer_sbatch(a, ["--parsable", "--wrap", "true"])[0] == 0
    code, _out, err = _answer_sbatch(a, ["--wrap", "true"])
    assert code == 76 and "walls-limits" in err
    code, _out, err = _answer_sbatch(a, ["--help"])
    assert code == 77 and "walls-limits" in err


@pytest.mark.parametrize("case,code", [
    (None, 0), (_case_policy, 77), (_case_dependency, 77), (_case_too_many_tasks, 77),
    (_case_no_jobs_allowed, 77), (_case_jobs_cap, 75), (_case_daily_cap, 76), (_case_squeue_fails, 75),
    (_case_count_corrupt, 77),
])
def test_test_only_answers_as_a_submission_would(broker, monkeypatch, case, code):
    kw = (case(broker) if case else None) or {}
    args = ["--test-only", *kw.pop("args", ["--wrap", "true"])]
    before = (broker.root / "submissions.json").read_text() if (broker.root / "submissions.json").exists() else None
    monkeypatch.setattr(B, "LOCK_WAIT", 0.2)
    proc = _hold_lock(broker, 30)                     # a test does not need the lock
    try:
        got, _out, err = _answer_sbatch(broker, args, **kw)
    finally:
        proc.kill()
        proc.wait()
    assert got == code, err
    if code:
        assert _kind(err) == {75: "later", 76: "tomorrow", 77: "never"}[code]
        assert not [c for c in broker.fake.of("sbatch")]
    else:
        assert "to start at" in err and "--test-only" in broker.fake.of("sbatch")[0]
    assert list((broker.root / "jobs").iterdir()) == []
    after = (broker.root / "submissions.json").read_text() if (broker.root / "submissions.json").exists() else None
    assert before == after and not (broker.root / "recent-unsettled.json").exists()
    # and the real submission gives the same code
    real, _out, _err = _answer_sbatch(broker, [a for a in args if a != "--test-only"], **kw)
    assert real == code


@pytest.mark.skipif(not shutil.which("perl"), reason="needs perl")
def test_client_reads_the_answer_of_a_broker_that_did_not_read_the_request(env):
    """At its connection cap the broker answers and closes at once."""
    import base64
    import socket as so
    import time

    if subprocess.run(["perl", *shim.PERL_MODULES, "-e1"], capture_output=True).returncode:
        pytest.skip("perl lacks the modules")
    path = str(env["tmp"] / "sock")
    server = so.socket(so.AF_UNIX, so.SOCK_STREAM)
    server.bind(path)
    server.listen(4)
    text = B.refusal_line("later", "too many Slurm requests at once; try again")

    def serve():
        for _ in range(3):
            conn, _addr = server.accept()
            conn.sendall(b"e " + base64.b64encode(text) + b"\nx 75\n")
            conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    bin_dir = env["tmp"] / "shims"
    bin_dir.mkdir()
    shim.install(bin_dir, path)
    big = {**os.environ, "BIG": "x" * 100_000}        # a request that does not fit a socket buffer
    for _ in range(3):
        res = subprocess.run([str(bin_dir / "sbatch"), "--wrap", "true"], capture_output=True, text=True, env=big)
        assert (res.returncode, res.stderr) == (75, text.decode()), res
        time.sleep(0.05)
    t.join(5)
    server.close()


def test_no_slurm_access_when_a_box_shares_the_hosts_processes(env):
    """Such a box can signal the programs walls runs for it (plan C25)."""
    cfg = C.effective({"slurm": {"enabled": True, "account": "a"}, "mounts": {"workdir": "/work"},
                       "apptainer": {"private_pid": False}}, str(env["proj"]))
    build = lambda **kw: build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="", **kw)
    for dry_run in (True, False):       # refused from the configuration, before anything is started
        with pytest.raises(LaunchError, match="gets no Slurm access"):
            B.open_session(build, cfg, dry_run=dry_run, raw={})
    cfg["apptainer"]["private_pid"] = True
    said = B.open_session(build, cfg, dry_run=True, raw={}).warnings
    assert not any("shares the host" in w for w in said) and any("first measures" in w for w in said)


class _Probe:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


@pytest.mark.parametrize("result, private, why", [
    (_Probe(0, "pid:[4026539999]\n"), True, ""),
    (_Probe(0, "SAME\n"), False, "host's process namespace"),              # a site that ignores --pid
    (_Probe(0, ""), False, "no namespace name"),
    (_Probe(0, "pid:[1]\npid:[2]\n"), False, "no namespace name"),
    (_Probe(0, "anything else"), False, "no namespace name"),
    (_Probe(255, "pid:[4026539999]\n", "FATAL: could not mount proc"), False, "could not mount proc"),
    (_Probe(255, "", "/usr/bin/readlink: executable file not found"), False, "no /usr/bin/readlink"),
    (subprocess.TimeoutExpired("apptainer", 1), False, "did not finish"),
    (OSError("no such program"), False, "could not be started"),
])
def test_the_probe_counts_only_a_clear_answer_as_private(monkeypatch, tmp_path, result, private, why):
    ours = os.readlink("/proc/self/ns/pid")
    seen = []

    def run(cmd, **kw):
        seen.append((cmd, kw))
        if isinstance(result, BaseException):
            raise result
        if result.stdout == "SAME\n":
            return _Probe(0, ours + "\n")
        return result
    monkeypatch.setattr(B.subprocess, "run", run)
    got = B.pid_namespace_is_private("/usr/bin/apptainer", tmp_path / "i.sif", ["--nv"], env={"PATH": "/usr/bin"})
    assert got[0] is private and why in got[1]
    cmd, kw = seen[0]
    # the namespace flags of a box and its extra arguments, nothing a box wrote: no home, no mounts
    assert cmd[:7] == ["/usr/bin/apptainer", "exec", "--userns", "--contain", "--cleanenv", "--no-mount",
                       "bind-paths,hostfs"]
    assert cmd[7:10] == ["--pid", "--ipc", "--nv"] and cmd[-2:] == ["/usr/bin/readlink", "/proc/self/ns/pid"]
    assert not any(a in cmd for a in ("--home", "--bind", "--env")) and kw["start_new_session"] is True


def test_a_start_with_slurm_access_measures_first(env, monkeypatch):
    """The probe is asked before the perl probe; a box that is not private gets no session."""
    import inspect
    source = inspect.getsource(B.open_session)
    assert source.index("pid_namespace_is_private(") < source.index("image_has_perl(apptainer, probe.image")
    assert source.index("check_safe(probe") < source.index("pid_namespace_is_private(")


# --- the read-back when squeue does not answer (plan C10) ---------------------

def _failing_read_back(broker, monkeypatch, err=b"slurm_load_jobs error: Unable to contact slurm controller\n",
                       then=None):
    """Make the read-back's squeue fail; *then* runs at its first call."""
    fake = broker.fake
    asked = []
    monkeypatch.setattr(B, "READ_BACK_PAUSE", 0.0)

    def runner(argv):
        if argv[0].endswith("squeue") and "--format=%l|%C|%D|%m" in argv:
            if not asked and then:
                then()
            asked.append(argv)
            return 1, b"", err
        return fake(argv)

    broker._run = runner
    return asked


def test_a_job_that_cannot_be_read_back_is_stopped_before_it_runs(broker, monkeypatch):
    asked = _failing_read_back(broker, monkeypatch)
    code, out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later") and "job 501" in err and "stopped before it ran" in err and not out
    assert len(asked) == B.READ_BACK_TRIES
    d = broker.root / "jobs" / "1"
    assert B.claim_state(d) == ("abandoned", "") and B.may_start(str(d), _job_environ(501)) is False
    assert broker.fake.of("scancel")[0][1:] == ["501"]
    assert json.loads((broker.root / "submissions.json").read_text())["count"] == 1     # it stays counted


def test_a_started_job_that_cannot_be_read_back_goes_on_with_a_warning(broker, monkeypatch):
    _failing_read_back(broker, monkeypatch,
                       then=lambda: B.create_claim(broker.root / "jobs" / "1", "started 501"))
    code, out, err = _answer_sbatch(broker, ["--parsable", "--wrap", "true"])
    assert code == 0 and out == "501\n" and "could not be checked against the limits" in err
    assert not broker.fake.of("scancel")


def test_a_job_that_is_over_already_passes_the_read_back(broker, monkeypatch):
    asked = _failing_read_back(broker, monkeypatch, err=b"slurm_load_jobs error: Invalid job id specified\n")
    code, out, err = _answer_sbatch(broker, ["--parsable", "--wrap", "true"])
    assert code == 0 and out == "501\n" and "could not be checked" not in err and len(asked) == 1


def test_the_read_back_asks_again_when_squeue_fails_once(broker, monkeypatch):
    fake = broker.fake
    fake.readback = "7-00:00:00|1|1|1G"
    monkeypatch.setattr(B, "READ_BACK_PAUSE", 0.0)
    asked = []

    def runner(argv):
        if argv[0].endswith("squeue") and "--format=%l|%C|%D|%m" in argv:
            asked.append(argv)
            if len(asked) == 1:
                return -9, b"", b""          # killed, as a box that shares the host's processes can do
        return fake(argv)

    broker._run = runner
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (77, "never") and "over a limit" in err and len(asked) == 2


def test_the_real_runner_takes_the_time_limit_of_the_read_back(broker, monkeypatch):
    seen = {}
    monkeypatch.setattr(B, "run_bounded", lambda argv, env, cwd, timeout, limit:
                        seen.update(timeout=timeout) or (0, b"15:00|1|1|1G\n", b""))
    broker._run = broker._run_command
    assert broker._read_back("501") is None and seen["timeout"] == B.READ_BACK_TIMEOUT


# --- jobs of another ledger of the same user (plan C9) --------------------------

def test_a_job_of_another_ledger_is_not_taken_for_this_ledgers(broker):
    """A second WALLS_HOME numbers its jobs from 1 too: its job walls:1 is not this ledger's job 1."""
    fake = broker.fake
    _sbatch(broker, ["--parsable", "job.sh"])                              # 501 in jobs/1
    assert B.create_claim(broker.root / "jobs" / "1", B.ABANDONED)          # given up here
    fake.queue = "900|RUNNING|walls:1\n"
    fake.elsewhere = {"900"}
    live = broker.live_jobs()
    assert [(j.job_id, j.ours) for j in live] == [("900", False)]
    usage = broker._usage(live)
    assert (usage.ghosts, usage.user_live, usage.live) == ([], 1, 0)       # not cancelled; one of the user's jobs
    with pytest.raises(B.Refused, match="not a running or pending job submitted from a walls box"):
        broker._scancel(["900"])
    fake.elsewhere = set()                                                 # the same line, of this ledger
    assert broker._usage(broker.live_jobs()).ghosts == ["900"]


def test_no_second_squeue_call_without_a_walls_comment(broker):
    broker.fake.queue = "700|RUNNING|\n701|PENDING|mine\n"
    assert [j.ours for j in broker.live_jobs()] == [None, None]
    assert not [c for c in broker.fake.of("squeue") if "--json" in c]


def test_a_job_missing_from_the_second_listing_is_asked_for_once_more(broker):
    fake = broker.fake
    fake.queue = "501|RUNNING|walls:1\n"
    fake.json_hides = {"501"}
    with pytest.raises(B.Refused) as exc:
        broker.live_jobs()
    assert exc.value.kind == "later" and len([c for c in fake.of("squeue") if "--json" in c]) == 2
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])           # and nothing is submitted
    assert (code, _kind(err)) == (75, "later") and not fake.of("sbatch")


def test_the_working_folders_are_read_from_json_only():
    text = json.dumps({"jobs": [
        {"job_id": 7, "array_job_id": {"set": True, "number": 5}, "current_working_directory": "/a\nwalls:1"},
        {"job_id": 9, "array_job_id": 0, "current_working_directory": "/b"}]})
    assert S.parse_workdirs(text) == {"5": "/a\nwalls:1", "9": "/b"}
    for bad in ("", "[]", '{"jobs": [{"job_id": "x", "current_working_directory": "/a"}]}',
                '{"jobs": [{"job_id": 3}]}', '{"jobs": 3}'):
        with pytest.raises(S.PolicyError):
            S.parse_workdirs(bad)


def test_a_ledger_reached_through_a_link_is_the_same_ledger(broker, tmp_path):
    link = tmp_path / "ledger-link"
    link.symlink_to(broker.root)
    live = S.parse_jobs("501|RUNNING|walls:1\n")
    reply = json.dumps({"jobs": [{"job_id": 501, "current_working_directory": f"{link}/jobs/1"}]}).encode()
    marked = B.mark_ours(live, lambda argv: (0, reply, b""), "/usr/bin/squeue", broker.root)
    assert marked[0].ours is True
    assert B.mark_ours(live, lambda argv: (1, b"", b"x"), "/usr/bin/squeue", broker.root) is None


# --- a box handles the jobs of its own walled folder only (plan C14) -------------

def _two_folders(broker):
    """Job 501 (jobs/1) of this box's folder and 502 (jobs/2) of another; both live."""
    broker.box_folder = "/folders/a"
    _sbatch(broker, ["--parsable", "job.sh"])
    broker.box_folder = "/folders/b"
    _sbatch(broker, ["--parsable", "job.sh"])
    broker.box_folder = "/folders/a"
    broker.fake.queue = "501|RUNNING|walls:1\n502|RUNNING|walls:2\n"
    broker.fake.scontrol = "JobId=502 JobName=x\n"
    for n, i in (("1", "501"), ("2", "502")):
        (broker.root / "jobs" / n / f"wrapper-{i}.log").write_text("log\n")


@pytest.mark.parametrize("cmd, args", [("scancel", ["502"]), ("scontrol", ["show", "job", "502"]),
                                       ("walls-job-log", ["502"])])
def test_a_box_does_not_handle_the_jobs_of_another_folder(broker, cmd, args):
    _two_folders(broker)
    with pytest.raises(B.Refused, match="another walled folder"):
        broker.handle(cmd, "/", args, [], None)
    assert not broker.fake.of("scancel")
    own = [a.replace("502", "501") for a in args]
    broker.fake.scontrol = f"JobId=501 JobName=x UserId={broker.user}(1)\n"
    assert broker.handle(cmd, "/", own, [], None)[0] == 0


def test_a_job_of_an_older_walls_is_handled_for_a_while(broker, monkeypatch):
    _two_folders(broker)
    spec = broker.root / "jobs" / "2" / "spec.json"
    data = json.loads(spec.read_text())
    del data["box_folder"]                                   # as 0.3.x wrote it
    spec.chmod(0o600)
    spec.write_text(json.dumps(data))
    assert broker.handle("scancel", "/", ["502"], [], None)[0] == 0
    assert broker.handle("walls-job-log", "/", ["502"], [], None)[1] == b"log\n"
    since = float((broker.root / B.PER_FOLDER_SINCE).read_text())
    monkeypatch.setattr(B, "_now", lambda: since + broker.limits.keep_days * 86400 + 1)
    with pytest.raises(B.Refused, match="On the host: scancel 502"):
        broker.handle("scancel", "/", ["502"], [], None)
    with pytest.raises(B.Refused, match="no walled folder on record"):
        broker.handle("walls-job-log", "/", ["502"], [], None)
    (broker.root / B.PER_FOLDER_SINCE).unlink()              # not known when: refused
    monkeypatch.setattr(B, "_now", lambda: since)
    with pytest.raises(B.Refused):
        broker.handle("scancel", "/", ["502"], [], None)


def test_the_time_of_the_first_start_is_written_once(broker):
    first = B.per_folder_since(broker.root)
    assert first is not None and B.per_folder_since(broker.root, create=True) == first
    assert (broker.root / B.PER_FOLDER_SINCE).stat().st_mode & 0o777 == 0o600


# --- what squeue and sacct show (plan C14) ----------------------------------------

@pytest.mark.parametrize("args", [
    ["-o", "%i %o"], ["--format=%.18i %Z"], ["-o", "%k"], ["-o", "%all"], ["-o", "%ALL"], ["-o", "%i %"],
    ["-O", "jobid,command"], ["-O", "JobID,WorkDir:80"], ["-O", "comment"], ["--Format=stdout"],
    ["--sort=o"], ["-S", "+i,-Z"], ["--yaml"], ["--yaml=v0.0.41"]])
def test_squeue_fields_a_box_may_not_see(args):
    with pytest.raises(S.PolicyError):
        S.plan_query("squeue", args, "me")


@pytest.mark.parametrize("args", [
    [], ["--format=%i;%t"], ["-o", "%.18i %.9P %.8j %.8u %.2t %.10M %.6D %R"], ["-h", "-o", "%i|%T|%l|%C|%m"],
    ["-O", "JobID:20,State,TimeLeft:.10"], ["--sort=+i,-t"], ["-l"], ["--start"], ["--json"]])
def test_squeue_fields_a_box_may_see(args):
    assert S.plan_query("squeue", args, "me")[0] == "--me"


@pytest.mark.parametrize("fields", [
    "ALL", "all", "jobid,workdir", "JobID,SubmitLine%200", "submitl", "s", "st", "std", "stdo", "comm", "co",
    "c", "admin", "work", "w", "jobid,ex", "ext", "syst", "sys", "nosuchfield", "jobid,,state", "%20"])
def test_sacct_fields_a_box_may_not_see(fields):
    with pytest.raises(S.PolicyError):
        S.plan_query("sacct", ["--format=" + fields], "me")


@pytest.mark.parametrize("fields", [
    "jobid,state", "JobID%20,JobName%-30,State,ExitCode,Elapsed", "job,sta,exi,ela", "jobidraw,start,end",
    "systemcpu,submit,stat", "user,account,partition,qos,reqmem,maxrss,alloctres%60", "cpu"])
def test_sacct_fields_a_box_may_see(fields):
    assert S.plan_query("sacct", ["--format=" + fields], "me")[0] == "--user=me"


def test_every_sacct_prefix_that_passes_names_only_fields_a_box_may_see():
    """However short the name: what sacct can take it for is never a hidden field."""
    known = [f.lower() for f in S.SACCT_FIELDS]
    assert S.SACCT_HIDDEN <= set(known)
    for field in known:
        for n in range(1, len(field) + 1):
            name = field[:n]
            try:
                S._sacct_format(name.upper())
            except S.PolicyError:
                continue
            matches = [name] if name in known else [f for f in known if f.startswith(name)]
            assert not set(matches) & S.SACCT_HIDDEN, name


def test_json_answers_are_written_again_from_allowed_keys(broker):
    answer = {"meta": {"command": ["squeue", "--me"]}, "errors": [], "jobs": [
        {"job_id": 7, "name": "n", "job_state": ["RUNNING"], "command": "/secret/run.sh --token=abc",
         "current_working_directory": "/secret", "comment": "c", "standard_output": "/secret/out",
         "submit_line": "sbatch --wrap 'x'", "script": "#!/bin/bash", "working_directory": "/s",
         "new_key_of_a_later_slurm": "?"}]}
    fake = broker.fake
    broker._run = lambda argv: (0, json.dumps(answer).encode(), b"") if "--json" in argv else fake(argv)
    for cmd in ("squeue", "sacct"):
        code, out, _err = broker.handle(cmd, "/", ["--json"], [], None)
        shown = json.loads(out)
        assert code == 0 and shown == {"errors": [], "jobs": [{"job_id": 7, "name": "n", "job_state": ["RUNNING"]}]}
    broker._run = lambda argv: (0, b"not json", b"")
    with pytest.raises(S.PolicyError):
        broker.handle("squeue", "/", ["--json"], [], None)


# --- the variables of jobs that are over (plan C15) --------------------------------

def test_the_variables_of_a_finished_job_are_emptied_and_their_names_kept(broker):
    env = (("TOKEN", "s3cret value"), ("MULTI", "a\nexport FAKE=1\nb"), ("PLAIN", "x"))
    _sbatch(broker, ["--parsable", "job.sh"], env=env)                    # 501 in jobs/1
    _sbatch(broker, ["--parsable", "job.sh"], env=env)                    # 502 in jobs/2, still live
    _sbatch(broker, ["--parsable", "job.sh"], env=env)                    # 503 in jobs/3, just submitted
    jobs = broker.root / "jobs"
    old = time.time() - B.UNSETTLED_FOR - 5
    for n in ("1", "2"):
        os.utime(jobs / n / "jobid", (old, old))
    (jobs / "1" / ".env.99.tmp").write_text("export TOKEN=left-by-a-crash\n")
    assert "s3cret value" in (jobs / "1" / "env").read_text()
    assert B.forget_env(broker.root, {"502"}, None) == 0                  # the live numbers are not known
    assert B.forget_env(broker.root, {"502"}, {1}) == 0                   # a live job carries the number
    assert B.forget_env(broker.root, {"502"}, {2}) == 1
    assert (jobs / "1" / "env").read_text() == ""
    assert (jobs / "1" / "env.names").read_text().split() == ["MULTI", "PLAIN", "TOKEN"]   # FAKE is no name: it was in a value
    assert not list((jobs / "1").glob(".*.tmp"))
    for n in ("2", "3"):                                                  # live; too new
        assert "s3cret value" in (jobs / n / "env").read_text() and not (jobs / n / "env.names").exists()
    assert B.forget_env(broker.root, {"502"}, {2}) == 0                   # once


def test_prune_forgets_the_variables(broker):
    _sbatch(broker, ["--parsable", "job.sh"], env=(("TOKEN", "s3cret"),))
    d = broker.root / "jobs" / "1"
    old = time.time() - 3600
    os.utime(d / "jobid", (old, old))
    assert B.prune(broker.root, set(), 14, numbers=set()) == 0            # the folder stays
    assert (d / "env").read_text() == "" and (d / "env.names").read_text() == "TOKEN\n"


def test_a_job_whose_variables_are_gone_does_not_start_again(broker, monkeypatch, capsys):
    _sbatch(broker, ["--parsable", "job.sh"])
    d = broker.root / "jobs" / "1"
    (d / "env.names").write_text("A\n")
    monkeypatch.setattr(os, "execve", lambda *a: pytest.fail("the job started"))
    for name, value in _job_environ(501).items():
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit) as exc:
        B.job_run(str(d))
    assert exc.value.code == 1 and "does not run again" in capsys.readouterr().err
    assert B.claim_state(d)[0] != "started"                               # and it claimed nothing


def test_the_log_keeps_no_values_of_export_and_no_wrapped_command():
    args = ["--parsable", "--export=ALL,TOKEN=abc,B=1", "--export", "NONE,K=v", "--wrap=curl -H secret", "--wrap",
            "echo secret", "--job-name=n", "job.sh"]
    assert B._masked(args) == ["--parsable", "--export=ALL,TOKEN=...,B=...", "--export", "NONE,K=...",
                               "--wrap=(14 characters)", "--wrap", "(11 characters)", "--job-name=n", "job.sh"]


def test_the_broker_log_of_a_submission_is_masked(broker):
    broker._log("sbatch", ["--parsable", "--export=TOKEN=abc", "--wrap", "echo s3cret"], 0, b"")
    broker._log("squeue", ["--name", "--export=TOKEN=abc"], 0, b"")       # other commands as they are
    text = (broker.root / "broker.log").read_text()
    assert text.count("abc") == 1
    assert "TOKEN=..." in text and "s3cret" not in text


# --- broker robustness (plan C17) -----------------------------------------------

def test_a_command_that_writes_too_much_is_cut_off_as_a_failure(tmp_path):
    code, out, err = B.run_bounded([sys.executable, "-c", "import sys; sys.stdout.write('x' * 300000)"],
                                   dict(os.environ), str(tmp_path), 30, 100000)
    assert code == B.TOO_MUCH and out == b"" and b"wrote more than" in err
    code, out, err = B.run_bounded([sys.executable, "-c", "import sys; sys.stderr.write('x' * 300000)"],
                                   dict(os.environ), str(tmp_path), 30, 100000)
    assert code == B.TOO_MUCH
    code, out, err = B.run_bounded([sys.executable, "-c", "print('ok'); import sys; sys.exit(3)"],
                                   dict(os.environ), str(tmp_path), 30, 100000)
    assert (code, out, err) == (3, b"ok\n", b"")
    code, out, err = B.run_bounded([sys.executable, "-c", "import time; time.sleep(30)"],
                                   dict(os.environ), str(tmp_path), 0.5, 100000)
    assert code == B.TIMED_OUT and b"did not answer in time" in err
    with pytest.raises(OSError):
        B.run_bounded([str(tmp_path / "missing")], {}, str(tmp_path), 5, 10)


def test_a_cut_off_list_of_jobs_refuses_the_submission(broker, monkeypatch):
    """Never a shorter list: the counts rest on it."""
    fake = broker.fake
    broker._run = lambda argv: ((B.TOO_MUCH, b"", b"walls: squeue wrote more than 64 MiB\n")
                                if argv[0].endswith("squeue") else fake(argv))
    code, _out, err = _answer_sbatch(broker, ["--wrap", "true"])
    assert (code, _kind(err)) == (75, "later") and not fake.of("sbatch")


def test_a_request_has_one_deadline_however_slowly_it_comes():
    import socket as so
    a, b = so.socketpair()
    stop = threading.Event()

    def dribble():                                   # a byte now and then, never a whole line
        while not stop.wait(0.05):
            try:
                b.sendall(b"x")
            except OSError:
                return

    try:
        reader = B._RequestReader(a, 0.6)
        b.sendall(b"walls-slurm 1\ncmd c3F1")
        assert reader.readline(100) == b"walls-slurm 1\n"
        threading.Thread(target=dribble, daemon=True).start()
        began = time.monotonic()
        with pytest.raises(so.timeout):
            reader.readline(10 ** 6)
        assert 0.4 < time.monotonic() - began < 5
    finally:
        stop.set()
        a.close()
        b.close()


def test_the_request_reader_returns_lines_and_respects_the_limit():
    import socket as so
    a, b = so.socketpair()
    try:
        reader = B._RequestReader(a, 5)
        b.sendall(b"one\ntwo\n" + b"y" * 50)
        assert reader.readline(100) == b"one\n" and reader.readline(100) == b"two\n"
        assert reader.readline(20) == b"y" * 20              # no newline within the limit
        b.close()
        assert reader.readline(100) == b"y" * 30 and reader.readline(100) == b""
    finally:
        a.close()


def test_a_job_makes_its_work_folder_and_variables_file_new(broker, monkeypatch, tmp_path):
    _sbatch(broker, ["--parsable", "job.sh"])
    d = broker.root / "jobs" / "1"
    shared = tmp_path / "shared-tmp"
    shared.mkdir()
    made = {}
    monkeypatch.setattr(os, "execve", lambda path, argv, env: made.update(argv=argv))
    monkeypatch.setattr(B, "fresh_session_keyring", lambda: True)
    for name, value in {**_job_environ(501), "TMPDIR": str(shared)}.items():
        monkeypatch.setenv(name, value)
    B.job_run(str(d))
    names = sorted(p.name for p in shared.iterdir())
    assert len(names) == 2 and names[0].startswith("walls-job-vars-") and names[1].startswith("walls-work-")
    assert (shared / names[1]).stat().st_mode & 0o777 == 0o700 and (shared / names[0]).stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(B.secrets, "token_hex", lambda n: names[1].rsplit("-", 1)[1])   # the name is taken
    (d / "started.job").unlink()
    (d / "claim").unlink()
    with pytest.raises(FileExistsError):
        B.job_run(str(d))


def test_the_auth_socket_of_the_site_is_kept_out_of_the_box():
    """Plan C8: socket= from AuthInfo, besides the usual folders."""
    tools = {"scontrol": "/usr/bin/scontrol"}
    config = b"AuthAltTypes = (null)\nAuthInfo                = cred_expire=120,socket=/opt/site/munge/munge.socket.2\nAuthType = auth/munge\n"
    assert B.auth_socket_folders(tools, lambda argv: (0, config, b"")) == ("/run/munge", "/var/run/munge",
                                                                         "/opt/site/munge")
    assert B.auth_socket_folders(tools, lambda argv: (0, b"AuthInfo = (null)\n", b"")) == B.MUNGE_FOLDERS
    assert B.auth_socket_folders(tools, lambda argv: (1, b"", b"down")) == B.MUNGE_FOLDERS
    assert B.auth_socket_folders(tools, lambda argv: (0, b"AuthInfo = socket=/munge.sock\n", b"")) == B.MUNGE_FOLDERS


def test_a_job_folder_that_cannot_be_made_is_a_refusal(broker, monkeypatch):
    """Plan B1: seen for real as an "internal error"; it is a refusal, and Slurm gets nothing."""
    def fail(self):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(B.Broker, "_new_job_dir", fail)
    with pytest.raises(B.Refused) as info:
        _sbatch(broker, ["job.sh"])
    assert info.value.kind == "later" and "nothing was submitted" in str(info.value)
    assert not broker.fake.of("sbatch")


# --- sbatch --group FILE: several submissions that stand or fall together (group-submission.md) ---

def group(b, text, args=("--parsable",), files=None, answer=False):
    """Submit the group *text*; *files* are the scripts a line may name.  Returns (code, out, err)."""
    files = {"group.txt": text, "job.sh": SCRIPT, **(files or {})}
    asked = []

    def ask(question):
        kind, _, value = question.partition(" path ")
        assert kind == "want", question
        name = base64.b64decode(value).decode()
        asked.append(name)
        if name not in files:
            raise B.NoScript("the box could not open the script file", kind="never")
        return files[name]

    call = b.answer if answer else b.handle
    code, out, err = call("sbatch", "/proj", ["--group", "group.txt", *args], [("A", "1")], ask)
    return code, out.decode(), err.decode()


def kind_of(err):
    found = B.REFUSAL_RE.findall(err)
    return (found[0][1] or "unknown") if len(found) == 1 else None


def counts(b):
    path = b.root / "submissions.json"
    return json.loads(path.read_text())["total"] if path.exists() else 0


def folders(b):
    return sorted((b.root / "jobs").iterdir(), key=lambda p: int(p.name))


def failing(b, nth, answer):
    """Let the *nth* real sbatch call (from 1) get *answer* instead of Slurm's."""
    fake, seen = b.fake, []

    def run(argv):
        if os.path.basename(argv[0]) == "sbatch" and "--test-only" not in argv:
            seen.append(argv)
            if len(seen) == nth:
                fake.calls.append(argv)
                return answer
        return fake(argv)

    b._run = run


# --- the file -----------------------------------------------------------------

def test_parse_group():
    text = "# two jobs\n\nsbatch --wrap 'echo a b'\n   -J x job.sh 1 2  \n"
    assert S.parse_group(text) == [["--wrap", "echo a b"], ["-J", "x", "job.sh", "1", "2"]]
    for bad in ("", "# nothing\n", "sbatch\n", "--wrap 'open\n", "a\0b\n", "--wrap x\n" * (S.MAX_GROUP_LINES + 1)):
        with pytest.raises(S.PolicyError):
            S.parse_group(bad)


def test_group_refs():
    got, named = S.group_refs(["-J", "n", "--time", "5", "--dependency=afterok:%1:77", "-d", "after:%2", "job.sh", "-d", "%1"], 3)
    assert named == [1, 2] and got == ["-J", "n", "--time", "5", f"--dependency=afterok:{S.group_placeholder(1)}:77", "-d",
                   f"after:{S.group_placeholder(2)}", "job.sh", "-d", "%1"]      # the script's arguments are its own
    assert S.group_refs(["-dafterok:%1", "--wrap", "echo %1"], 2) == ([f"-dafterok:{S.group_placeholder(1)}",
                                                                       "--wrap", "echo %1"], [1])
    assert S.group_refs(["-J", "x", "--wrap", "true"], 2)[1] == []
    assert S.is_group_placeholder(S.group_placeholder(7) + "_3") and not S.is_group_placeholder("501")
    for args, line in ((["-d", "afterok:%2"], 2), (["--dependency=afterok:%0"], 2), (["-dafterok:%1"], 1)):
        with pytest.raises(S.PolicyError, match="earlier line"):
            S.group_refs(args, line)


# --- the seven cases of the request -----------------------------------------------

def test_1_two_lines_within_the_limits(broker):
    code, out, err = group(broker, "sbatch --wrap 'echo one'\nsbatch --array=1-2 -J second job.sh arg\n")
    assert (code, out) == (0, "501\n502\n"), err
    first, second = broker.fake.of("sbatch")
    assert "--hold" in first and "--hold" in second and "--array=1-2" in second and "--job-name=second" in second
    release = [c for c in broker.fake.of("scontrol") if "release" in c]
    assert release == [["/usr/bin/scontrol", "release", "501,502"]]
    # in order: both submitted, both read back, then released
    order = [os.path.basename(c[0]) + (":release" if "release" in c else "") for c in broker.fake.calls
             if os.path.basename(c[0]) in ("sbatch", "scontrol") or "--format=%l|%C|%D|%m" in c]
    assert order == ["sbatch", "sbatch", "squeue", "squeue", "scontrol:release"]
    assert counts(broker) == 2
    dirs = folders(broker)
    assert [(d / "jobid").read_text() for d in dirs] == ["501\n", "502\n"]
    assert not any((d / B.GROUP_HELD).exists() or (d / B.CLAIM).exists() for d in dirs)
    assert json.loads((dirs[1] / "spec.json").read_text())["args"] == ["arg"]
    # without --parsable: sbatch's own line per job
    code, out, err = group(broker, "--wrap true\n", args=())
    assert out == "Submitted batch job 503\n" and "walls-job-log" in err
    # the jobs count as live: two tasks of the array and the two single ones
    broker.fake.queue = "501|PENDING|walls:1\n502_1|PENDING|walls:2\n502_2|PENDING|walls:2\n503|PENDING|walls:3\n"
    code, out, err = group(broker, "--wrap true\n", answer=True)
    assert code == 75 and kind_of(err) == "later"


def test_2_a_line_slurm_rejects_leaves_no_job(broker):
    failing(broker, 2, (1, b"", b"sbatch: error: Batch job submission failed: Invalid qos specification\n"))
    broker.fake.scancel_fails = True
    code, out, err = group(broker, "--wrap one\n--wrap two\n--wrap three\n", answer=True)
    assert code == 1 and out == "" and "line 2 of the group was not taken by Slurm" in err
    assert "Invalid qos" in err and "501" in err and "stopped before they ran" in err
    assert len(broker.fake.of("sbatch")) == 2                       # the third line was never submitted
    assert not [c for c in broker.fake.of("scontrol") if "release" in c]
    assert ["/usr/bin/scancel", "501"] in broker.fake.of("scancel")
    (only,) = folders(broker)                                       # the rejected line's folder is gone
    assert B.claim_state(only)[0] == "abandoned"                    # its script never runs, whatever scancel did
    assert counts(broker) == 1                                      # the first line counts, the second does not
    # and a job that was given up is not counted as live
    broker.fake.queue = "501|PENDING|walls:1\n"
    assert broker._usage(broker.live_jobs()).live == 0


@pytest.mark.parametrize("limits,queue,done,text,kind", [
    ({}, "", 0, "--array=1-3 --wrap a\n--wrap b\n", "later"),                       # 4 jobs, the folder allows 3
    ({"max_jobs": 9, "user_max_jobs": 3}, "", 0, "--wrap a\n--wrap b\n--wrap c\n--wrap d\n", "later"),
    ({}, "7|RUNNING|walls:9\n8|RUNNING|walls:9\n", 0, "--wrap a\n--wrap b\n", "later"),
    ({}, "", 3, "--wrap a\n--wrap b\n", "tomorrow"),                                # 3 of 4 made, the group is 2
    ({"max_submissions_per_day": 9, "user_max_submissions_per_day": 4}, "", 3, "--wrap a\n--wrap b\n", "tomorrow"),
])
def test_3_over_the_counts_nothing_is_submitted(broker, limits, queue, done, text, kind):
    broker.limits = dataclasses.replace(broker.limits, **limits)
    broker.fake.queue = queue
    if done:
        (broker.root / "submissions.json").write_text(json.dumps(
            {"date": B._today(), "count": done, "total": done, "folders": {broker.box_folder: done}}))
    code, out, err = group(broker, text, answer=True)
    assert kind_of(err) == kind and code == B.EXIT_CODES[kind], err
    assert not broker.fake.of("sbatch") and counts(broker) == done and folders(broker) == []
    if kind == "tomorrow":
        assert "would add 2" in err


@pytest.mark.parametrize("text,said", [
    ("--wrap ok\n--time=600 --wrap long\n", "line 2 of the group: the job asks for a time limit"),
    ("--cpus-per-task=64 --wrap big\n--wrap ok\n", "line 1 of the group"),
    ("--wrap ok\n--wait --wrap x\n", "line 2 of the group: --wait cannot stand on a line"),
    ("--wrap ok\n--parsable --wrap x\n", "line 2 of the group: --parsable"),
    ("--wrap ok\n--test-only --wrap x\n", "line 2 of the group: --test-only"),
    ("--wrap ok\n--group other.txt\n", "line 2 of the group: --group"),
    ("--wrap ok\n-J only-options\n", "line 2 of the group: the line names neither a script nor --wrap"),
    ("--wrap ok\nmissing.sh\n", "line 2 of the group: Unable to open file missing.sh"),
    ("--wrap ok\n--no-such-option --wrap x\n", "line 2 of the group"),
    ("--wrap ok\n--partition=gpu --wrap x\n", "line 2 of the group: partition gpu is not allowed"),
])
def test_4_one_bad_line_refuses_the_group(broker, text, said):
    code, out, err = group(broker, text, answer=True)
    assert code == 77 and kind_of(err) == "never" and said in err, err
    assert not broker.fake.of("sbatch") and counts(broker) == 0 and folders(broker) == []


def test_5_a_dependency_on_an_earlier_line(broker):
    code, out, err = group(broker, "--wrap a\n--dependency=afterok:%1 --wrap b\n-d afterany:%1:%2 job.sh\n")
    assert (code, out) == (0, "501\n502\n503\n"), err
    first, second, third = broker.fake.of("sbatch")
    assert not any(a.startswith("--dependency") for a in first)
    assert "--dependency=afterok:501" in second and "--dependency=afterany:501:502" in third
    assert S.group_placeholder(1) not in " ".join(second + third)
    for text in ("--wrap a\n--dependency=afterok:%3 --wrap b\n", "--dependency=afterok:%2 --wrap a\n--wrap b\n",
                 "--dependency=afterok:%1 --wrap a\n"):
        code, out, err = group(broker, text, answer=True)
        assert code == 77 and "does not name an earlier line" in err
    assert len(broker.fake.of("sbatch")) == 3
    # a job that is not the user's is refused as for a single submission, a job of a box is fine
    code, out, err = group(broker, "--wrap a\n-d afterok:424242:%1 --wrap b\n", answer=True)
    assert code == 77 and "424242 in --dependency" in err and len(broker.fake.of("sbatch")) == 3
    code, out, err = group(broker, "-d afterok:501 --wrap a\n")
    assert code == 0 and "--dependency=afterok:501" in broker.fake.of("sbatch")[-1]


def test_6_a_line_slurm_does_not_answer(broker, monkeypatch):
    # the claim can be made: the late line is given up, and so is the first: it is safe to try again
    failing(broker, 2, (B.TIMED_OUT, b"", b"walls: sbatch did not answer in time\n"))
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "line 2 of the group" in err and "501" in err
    first, second = folders(broker)
    assert B.claim_state(first)[0] == "abandoned" and B.claim_state(second)[0] == "abandoned"
    assert ["/usr/bin/scancel", "501"] in broker.fake.of("scancel")
    # the claim can neither be made nor read: nobody knows, and the same group is refused for a while
    failing(broker, 2, (B.TIMED_OUT, b"", b"walls: sbatch did not answer in time\n"))

    def no_claim(job_dir, text):
        if text == B.ABANDONED and int(job_dir.name) == 4:
            raise OSError(5, "Input/output error")
        return real_claim(job_dir, text)

    real_claim = B.create_claim
    monkeypatch.setattr(B, "create_claim", no_claim)
    monkeypatch.setattr(B, "claim_state", lambda d, real=B.claim_state: ("unreadable", "") if int(d.name) == 4 else real(d))
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code == 74 and kind_of(err) == "unknown", err
    assert "Jobs of the group that may exist: 502" in err and "Look with squeue" in err
    assert B.claim_state(folders(broker)[2])[0] == "abandoned"      # line 1 of this group was given up
    made = len(broker.fake.of("sbatch"))
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code == 74 and "identical submission" in err and len(broker.fake.of("sbatch")) == made
    code, out, err = group(broker, "--wrap one\n--wrap other\n", answer=True)      # another group is not held up
    assert "identical submission" not in err


def test_7_test_only_submits_and_counts_nothing(broker):
    text = "--wrap a\n--dependency=afterok:%1,afterany:77 --array=1-2 --wrap b\n"
    broker.fake.queue = "77|RUNNING|(null)\n"
    code, out, err = group(broker, text, args=("--test-only",), answer=True)
    assert code == 0 and err.count("to start at") == 2 and "line 2 of the group: " in err
    tried = broker.fake.of("sbatch")
    assert len(tried) == 2 and all("--test-only" in c and "--hold" not in c for c in tried)
    assert "--dependency=afterany:77" in tried[1]                   # the earlier line's job does not exist yet
    assert counts(broker) == 0 and folders(broker) == [] and not broker.fake.of("scontrol")
    # the same answers as the real group would get
    for bad, code_, kind in (("--wrap a\n--time=600 --wrap b\n", 77, "never"),
                             ("--array=1-3 --wrap a\n--wrap b\n", 75, "later")):
        for args in (("--test-only",), ()):
            code, out, err = group(broker, bad, args=args, answer=True)
            assert (code, kind_of(err)) == (code_, kind)
    assert len(broker.fake.of("sbatch")) == 2
    # Slurm's own verdict on a line is the group's
    fake, tried = broker.fake, []

    def second_fails(argv):
        if "--test-only" in argv:
            tried.append(argv)
            if len(tried) == 2:
                return 1, b"", b"allocation failure: Invalid account\n"
        return fake(argv)

    broker._run = second_fails
    code, out, err = group(broker, "--wrap a\n--wrap b\n--wrap c\n", args=("--test-only",), answer=True)
    assert code == 1 and "line 2 of the group: allocation failure: Invalid account" in err and len(tried) == 2
    assert counts(broker) == 0 and folders(broker) == []


# --- held, then released ----------------------------------------------------------

def test_a_job_over_a_limit_as_slurm_has_it_stops_the_group(broker):
    broker.fake.readback = "2:00:00|1|1|1G"
    code, out, err = group(broker, "--wrap a\n--wrap b\n", answer=True)
    assert code == 77 and kind_of(err) == "never" and "line 1 of the group: job 501 is over a limit" in err
    assert not [c for c in broker.fake.of("scontrol") if "release" in c]
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker)) and len(folders(broker)) == 2
    assert ["/usr/bin/scancel", "501", "502"] in broker.fake.of("scancel") and counts(broker) == 2


def test_a_release_that_fails_stops_the_group(broker):
    fake = broker.fake
    broker._run = lambda argv: (1, b"", b"slurm_update error: Access denied\n") if "release" in argv else fake(argv)
    code, out, err = group(broker, "--wrap a\n--wrap b\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "did not release them" in err and "Access denied" in err
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker))
    # half released: one job had started before it could be given up
    def started(argv):
        if "release" in argv:
            B.create_claim(folders(broker)[2], "started 503\n")       # line 1 of this group runs already
            return 1, b"", b"slurm_update error: timeout\n"
        return fake(argv)

    broker._run = started
    code, out, err = group(broker, "--wrap c\n--wrap d\n", answer=True)
    assert code == 74 and kind_of(err) == "unknown" and "503 of the group may have run" in err
    assert "Jobs of the group that may exist: 503, 504" in err
    code, out, err = group(broker, "--wrap c\n--wrap d\n", answer=True)
    assert code == 74 and "identical submission" in err


def test_a_group_left_held_is_given_up_by_the_next_count(broker):
    """The broker died between submitting and releasing: the jobs stay held, and must not count for ever."""
    fake = broker.fake

    def dies(argv):
        if "release" in argv:
            raise KeyboardInterrupt
        return fake(argv)

    broker._run = dies
    with pytest.raises(KeyboardInterrupt):
        group(broker, "--wrap a\n--wrap b\n")
    broker._run = fake
    fake.queue = "501|PENDING|walls:1\n502|PENDING|walls:2\n"
    first, second = folders(broker)
    assert (first / B.GROUP_HELD).exists() and broker._usage(broker.live_jobs()).live == 2
    old = time.time() - B.GROUP_HELD_FOR - 5
    os.utime(first / B.GROUP_HELD, (old, old))
    os.utime(second / B.GROUP_HELD, (old, old))
    usage = broker._usage(broker.live_jobs())
    assert usage.live == 0 and usage.ghosts == ["501", "502"]
    assert B.claim_state(first)[0] == "abandoned"
    code, out, err = group(broker, "--wrap c\n")                     # and the next submission cancels them
    assert code == 0 and ["/usr/bin/scancel", "501", "502"] in fake.of("scancel")


def test_what_stands_beside_group(broker):
    for args, said in ((("--wait",), "not --wait"), (("--time=5",), "not --time"), (("--wrap", "x"), "not --wrap")):
        code, out, err = group(broker, "--wrap a\n", args=args, answer=True)
        assert code == 77 and said in err, err
    files = {"job.sh": SCRIPT}
    code, out, err = broker.answer("sbatch", "/proj", ["--group", "group.txt", "job.sh"], [], lambda q: files["job.sh"])
    assert code == 77 and "a script or --wrap" in err.decode()
    code, out, err = broker.answer("sbatch", "/proj", ["--group", "gone.txt"], [],
                                   lambda q: (_ for _ in ()).throw(B.NoScript("no", kind="never")))
    assert code == 77 and "Unable to open file gone.txt" in err.decode()
    with pytest.raises(S.PolicyError, match="cannot be"):
        S.plan_sbatch(S.parse_sbatch(["job.sh"]), "#!/bin/sh\n#SBATCH --group=x\n", broker.limits)
    assert not broker.fake.of("sbatch")


# --- what the review of the group submission found (2026-12-12) ---------------

def test_a_stand_in_id_written_by_the_box_is_refused(broker):
    """Only %N puts a stand-in id into a line; the same digits typed by the box name no job."""
    one, two = S.group_placeholder(1), S.group_placeholder(2)
    script = f"#!/bin/sh\n#SBATCH --dependency=afterok:{one}\ntrue\n"
    for text, files in ((f"-d afterok:{two} --wrap a\n--wrap b\n", None),           # a later line, by its digits
                        (f"-d afterok:{one} --wrap a\n", None),                       # itself
                        (f"--wrap a\n-d afterok:{one} --wrap b\n", None),            # an earlier line, but not by %1
                        ("--wrap a\nlate.sh\n", {"late.sh": script}),                # in a #SBATCH line
                        (f"--wrap a\n--wrap b\n-d afterok:%1:{two} --wrap c\n", None)):
        for args in ((), ("--test-only",)):                                          # the same answer both ways
            code, out, err = group(broker, text, args=args, files=files, answer=True)
            assert code == 77 and "is not a job id" in err, (text, err)
    assert not broker.fake.of("sbatch") and folders(broker) == []
    # outside a group the digits are a job id like any other: not one of the user's jobs
    code, out, err = _answer_sbatch(broker, ["-d", f"afterok:{one}", "--wrap", "true"])
    assert code == 77 and f"{one} in --dependency" in err and not broker.fake.of("sbatch")


def test_a_group_too_large_is_refused(broker, monkeypatch):
    monkeypatch.setattr(S, "MAX_GROUP_BYTES", 2000)
    big = "#!/bin/sh\n" + "# padding\n" * 150
    code, out, err = group(broker, "a.sh\nb.sh\n", files={"a.sh": big, "b.sh": big}, answer=True)
    assert code == 77 and "larger together" in err and "line 2 of the group" in err and not broker.fake.of("sbatch")


def test_a_failure_of_walls_on_a_later_line_gives_up_the_earlier(broker, monkeypatch):
    """The record cannot be written for line 2 (a full quota): line 1 is not left held."""
    real = B._write_atomic

    def full(path, text, mode):
        if path.name == "script" and path.parent.name == "2":
            raise OSError(122, "Disk quota exceeded")
        return real(path, text, mode)

    monkeypatch.setattr(B, "_write_atomic", full)
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "line 2 of the group" in err and "internal error" not in err
    (first,) = folders(broker)
    assert B.claim_state(first)[0] == "abandoned" and ["/usr/bin/scancel", "501"] in broker.fake.of("scancel")
    assert "501" in err and "stopped before they ran" in err


def test_a_line_whose_job_exists_but_is_not_recorded_is_given_up_too(broker, monkeypatch):
    calls = []

    def count(self):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(5, "Input/output error")
        return real(self)

    real = B.Broker._count_submission
    monkeypatch.setattr(B.Broker, "_count_submission", count)
    code, out, err = group(broker, "--wrap one\n--wrap two\n--wrap three\n", answer=True)
    assert code == 74 and kind_of(err) == "unknown" and "Jobs of the group that may exist: 501, 502" in err
    first, second = folders(broker)
    assert B.claim_state(first)[0] == "abandoned" and B.claim_state(second)[0] == "abandoned"
    assert ["/usr/bin/scancel", "501", "502"] in broker.fake.of("scancel") and len(broker.fake.of("sbatch")) == 2


def test_a_job_that_cannot_be_read_back_stops_the_group(broker, monkeypatch):
    monkeypatch.setattr(B, "READ_BACK_PAUSE", 0.0)
    fake = broker.fake
    broker._run = lambda argv: ((1, b"", b"squeue: error\n") if "--format=%l|%C|%D|%m" in argv else fake(argv))
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "could not be checked" in err
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker))
    assert not [c for c in fake.of("scontrol") if "release" in c]
    # and anything else going wrong there gives the group up as well
    monkeypatch.setattr(B.Broker, "_read_back", lambda self, job_id: (_ for _ in ()).throw(RuntimeError("boom")))
    code, out, err = group(broker, "--wrap three\n--wrap four\n", answer=True)
    assert code == 75 and "walls failed while the group was checked" in err and "internal error" not in err
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker)) and len(folders(broker)) == 4


def test_a_count_during_a_group_does_not_let_it_succeed_half(broker):
    """Another request counts while line 2 is submitted, and line 1's mark looks old to it."""
    fake, seen = broker.fake, []

    def run(argv):
        if os.path.basename(argv[0]) == "sbatch":
            seen.append(argv)
            if len(seen) == 2:                      # line 1 is submitted and held; make its mark old, and count
                first = folders(broker)[0]
                old = time.time() - B.GROUP_HELD_FOR - 5
                os.utime(first / B.GROUP_HELD, (old, old))
                fake.queue = "501|PENDING|walls:1\n"
                broker._usage(broker.live_jobs())
                fake.queue = ""
        return fake(argv)

    broker._run = run
    code, out, err = group(broker, "--wrap one\n--wrap two\n", answer=True)
    assert code != 0 and "501" in err and "given up while the group was being submitted" in err, (code, out, err)
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker))


def test_marks_are_kept_fresh_and_an_old_mark_on_a_released_job_is_only_removed(broker):
    fake, ages = broker.fake, []

    def run(argv):
        if "release" in argv:
            ages.extend(time.time() - (d / B.GROUP_HELD).stat().st_mtime for d in folders(broker))
            raise KeyboardInterrupt                 # the broker ends here: released or not, the marks stay
        if os.path.basename(argv[0]) == "sbatch":
            for d in folders(broker):               # each step finds the earlier marks old and makes them new
                old = time.time() - 1000
                os.utime(d / B.GROUP_HELD, (old, old))
        return fake(argv)

    broker._run = run
    with pytest.raises(KeyboardInterrupt):
        group(broker, "--wrap one\n--wrap two\n--wrap three\n")
    assert len(ages) == 3 and max(ages) < 60
    broker._run = fake
    first, second, third = folders(broker)
    old = time.time() - B.GROUP_HELD_FOR - 5
    for d in (first, second, third):
        os.utime(d / B.GROUP_HELD, (old, old))
    fake.queue = "501|PENDING|walls:1\n"
    fake.priority = 52834                           # Slurm released it: it waits its turn like any job
    usage = broker._usage(broker.live_jobs())
    assert usage.live == 1 and usage.ghosts == [] and B.claim_state(first)[0] == "none"
    assert not (first / B.GROUP_HELD).exists() and (second / B.GROUP_HELD).exists()
    fake.queue = "502|PENDING|walls:2\n"
    # Slurm does not say: nothing is given up
    fake.priority = 0
    broker._run = lambda argv: (1, b"", b"") if "--format=%F|%Q" in argv else fake(argv)
    assert broker._usage(broker.live_jobs()).live == 1 and B.claim_state(second)[0] == "none"
    assert (second / B.GROUP_HELD).exists()         # and the mark stays, for a count that gets an answer
    # one question for all the marked jobs, and a held job with a dependency is held like any other
    asked = []
    broker._run = lambda argv: (asked.append(argv) if "--format=%F|%Q" in argv else None) or fake(argv)
    fake.queue = "502|PENDING|walls:2\n503|PENDING|walls:3\n"
    usage = broker._usage(broker.live_jobs())
    assert len(asked) == 1 and "--jobs=502,503" in asked[0] and usage.ghosts == ["502", "503"]


def test_a_mark_made_new_while_slurm_is_asked_saves_the_job(broker):
    """The group's broker was only slow: it touches the mark while another count waits for squeue."""
    fake = broker.fake

    def dies(argv):
        if "release" in argv:
            raise KeyboardInterrupt
        return fake(argv)

    broker._run = dies
    with pytest.raises(KeyboardInterrupt):
        group(broker, "--wrap a\n")
    (only,) = folders(broker)
    old = time.time() - B.GROUP_HELD_FOR - 5
    os.utime(only / B.GROUP_HELD, (old, old))

    def slow(argv):
        if "--format=%F|%Q" in argv:
            os.utime(only / B.GROUP_HELD)
        return fake(argv)

    broker._run = slow
    fake.queue = "501|PENDING|walls:1\n"
    usage = broker._usage(broker.live_jobs())
    assert usage.live == 1 and usage.ghosts == [] and B.claim_state(only)[0] == "none"


def test_the_marks_are_made_new_before_each_line(broker):
    fake, ages = broker.fake, []

    def run(argv):
        if os.path.basename(argv[0]) == "sbatch":
            ages.append([time.time() - (d / B.GROUP_HELD).stat().st_mtime for d in folders(broker)
                         if (d / B.GROUP_HELD).exists() and (d / "jobid").exists()])
            for d in folders(broker):
                if (d / B.GROUP_HELD).exists():
                    old = time.time() - 1000
                    os.utime(d / B.GROUP_HELD, (old, old))
        return fake(argv)

    broker._run = run
    code, out, err = group(broker, "--wrap one\n--wrap two\n--wrap three\n")
    assert code == 0 and [len(a) for a in ages] == [0, 1, 2] and all(age < 60 for a in ages for age in a), ages


def test_the_size_of_a_group_is_counted_in_bytes(broker, monkeypatch):
    monkeypatch.setattr(S, "MAX_GROUP_BYTES", 2000)
    wide = "#!/bin/sh\n# " + "\U0001F600" * 300 + "\n"          # 300 characters, 1200 bytes
    code, out, err = group(broker, "a.sh\nb.sh\n", files={"a.sh": wide, "b.sh": wide}, answer=True)
    assert code == 77 and "larger together" in err and not broker.fake.of("sbatch")


def test_slow_checks_stop_a_group_before_its_first_line(broker, monkeypatch):
    """The lock was held long by the checks alone: nothing is submitted, and nothing counted."""
    fake, clock = broker.fake, [1000.0]
    monkeypatch.setattr(B.time, "monotonic", lambda: clock[0])

    def slow(argv):
        if os.path.basename(argv[0]) == "squeue":
            clock[0] += 250.0
        return fake(argv)

    broker._run = slow
    code, out, err = group(broker, "--wrap a\n--wrap b\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "line 1 of the group" in err and "too slowly" in err, err
    assert not fake.of("sbatch") and counts(broker) == 0 and folders(broker) == []


def test_a_group_does_not_hold_the_lock_longer_than_others_wait(broker, monkeypatch):
    """Slurm answers slowly: the group is given up before another box would be told the lock is stuck."""
    assert B.GROUP_LOCK_FOR < B.LOCK_WAIT and B.GROUP_LOCK_FOR >= 2 * B.COMMAND_TIMEOUT
    fake, clock = broker.fake, [1000.0]
    monkeypatch.setattr(B.time, "monotonic", lambda: clock[0])

    def slow(argv):
        if os.path.basename(argv[0]) == "sbatch":
            clock[0] += 130.0
        return fake(argv)

    broker._run = slow
    code, out, err = group(broker, "--wrap a\n--wrap b\n--wrap c\n", answer=True)
    assert code == 75 and kind_of(err) == "later" and "line 3 of the group" in err and "too slowly" in err, err
    assert len(fake.of("sbatch")) == 2 and ["/usr/bin/scancel", "501", "502"] in fake.of("scancel")
    assert all(B.claim_state(d)[0] == "abandoned" for d in folders(broker)) and len(folders(broker)) == 2
    clock[0] = 5000.0                                # and a group that is fast enough is not stopped
    broker._run = fake
    code, out, err = group(broker, "--wrap a\n--wrap b\n", answer=True)
    assert code == 0, err


def test_the_relay_s_proxy_variables_are_not_handed_to_a_job(broker):
    """A job's box has no relay: the variables that point at it stay in the box (single job and group)."""
    from walls import relay as R
    broker.not_for_jobs = dict(R.BOX_ENV)
    box_env = [*R.BOX_ENV.items(), ("KEPT", "1"), ("https_proxy_note", R.BOX_PROXY), ("ALL_PROXY", "http://other:1")]
    code, out, err = broker.handle("sbatch", "/proj", ["--parsable", "--wrap", "true"], box_env, lambda q: SCRIPT)
    assert code == 0, err
    files = {"group.txt": "--wrap a\n--wrap b\n"}
    ask = lambda q: files[base64.b64decode(q.partition(" path ")[2]).decode()]      # noqa: E731
    code, out, err = broker.handle("sbatch", "/proj", ["--parsable", "--group", "group.txt"], box_env, ask)
    assert code == 0, err
    for d in folders(broker):
        text = (d / "env").read_text()
        assert "KEPT" in text and "ALL_PROXY" in text and "https_proxy_note" in text
        names = [line.split("=", 1)[0].replace("export ", "") for line in text.splitlines()]
        assert not set(names) & set(R.BOX_ENV), names
    # a box that set the variable to something else keeps its own value
    broker.handle("sbatch", "/proj", ["--parsable", "--wrap", "true"], [("https_proxy", "http://mine:8080")], lambda q: SCRIPT)
    assert "http://mine:8080" in (folders(broker)[-1] / "env").read_text()



def test_the_broker_goes_on_after_accept_failed_for_a_moment(broker, monkeypatch):
    """Out of file descriptors, then out of threads, then an error that does not pass."""
    waited, served = [], []
    monkeypatch.setattr(B.time, "sleep", waited.append)

    class Conn:
        closed = False

        def close(self):
            self.closed = True

    conns = [Conn(), Conn()]
    steps = [OSError(errno.EMFILE, "x"), OSError(errno.ECONNABORTED, "x"), conns[0], conns[1], OSError(errno.EBADF, "x")]

    class Sock:
        def accept(self):
            step = steps.pop(0)
            if isinstance(step, OSError):
                raise step
            return step, None

        def close(self):
            pass

    class Thread:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            if self.args[0] is conns[0]:
                raise RuntimeError("can't start new thread")
            served.append(self.args[0])

    monkeypatch.setattr(B.threading, "Thread", Thread)
    broker._sock = Sock()
    broker._accept()
    assert steps == [] and waited == [0.2, 0.2] and served == [conns[1]]
    assert conns[0].closed and not conns[1].closed
    assert sum(broker._slots.acquire(blocking=False) for _ in range(B.MAX_CONNECTIONS)) == B.MAX_CONNECTIONS - 1
