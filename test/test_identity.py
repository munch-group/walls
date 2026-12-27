"""The user's name and email for git in a box (`walls.identity`)."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import identity as ID
from walls import info as I
from walls import provision as P
from walls import settings as S
from walls.cli import walls
from walls.identity import read             # the real one: conftest puts a stand-in into the module
from walls.launch import build_command, write_info

BOTH = "[user]\n\tname = Ann Other\n\temail = ann@example.org\n"
IN_BOX = "GIT_CONFIG_SYSTEM=/walls/info/gitconfig"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    home, proj = tmp_path / "home", tmp_path / "shared" / "proj"
    for d in (home, proj):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("COLUMNS", "10000")
    for name in [n for n in os.environ if n.startswith("GIT_")] + ["XDG_CONFIG_HOME", "WALLS_BOX"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(proj)
    monkeypatch.setattr(ID, "read", read)
    return {"home": home, "proj": proj, "tmp": tmp_path}


def settings(env: Dict[str, Path], text: str, name: str = ".gitconfig") -> None:
    path = env["home"] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def git(env: Dict[str, Path], cwd: Path, *args: str, **more: str) -> subprocess.CompletedProcess:
    """Git as in a box: a home of its own, and the file from walls as the system settings."""
    boxhome = env["tmp"] / "boxhome"
    boxhome.mkdir(exist_ok=True)
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env={"PATH": os.environ["PATH"], "HOME": str(boxhome), **more})


# --- reading ----------------------------------------------------------------------

@pytest.mark.parametrize("files", [
    {".gitconfig": BOTH},
    {".gitconfig": "[include]\n\tpath = more\n", "more": BOTH},
    {".gitconfig": "[core]\n\teditor = vi\n", ".config/git/config": BOTH},
    {".gitconfig": "[user]\n\tname = Old\n\temail = old@example.org\n" + BOTH},
])
def test_the_identity_is_found_where_git_finds_it(env: dict, files: Dict[str, str]) -> None:
    for name, text in files.items():
        settings(env, text, name)
    who = read()
    assert (who.name, who.email, who.why) == ("Ann Other", "ann@example.org", "")


def test_a_repository_and_the_environment_are_not_read(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    settings(env, BOTH)
    subprocess.run(["git", "init", "--quiet"], cwd=env["proj"], check=True)
    subprocess.run(["git", "config", "user.name", "Planted"], cwd=env["proj"], check=True)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Planted")
    assert read([env["proj"]]).name == "Ann Other"


@pytest.mark.parametrize("text,why,fault", [
    ("", "user.name and user.email are not set", False),
    ("[user]\n\tname = Ann\n", "user.email is not set", False),
    ("[user]\n\tname\n\temail = a@b\n", "user.name is not set", False),
    ("[user]\n\tname = \"\"\n\temail = a@b\n", "user.name is not set", False),
    (BOTH + "[includeIf \"gitdir:~/work/\"]\n\tpath = work\n", "includeIf", False),
    (BOTH + "[INCLUDEIF \"gitdir:~/work/\"]\n\tpath = work\n", "includeIf", False),
    ("[user\n", "could not read", True),
    ("[user]\n\tname = \"a\\nb\"\n\temail = a@b\n", "cannot be handed over", True),
    ("[user]\n\tname = \"\\\"<>\"\n\temail = a@b\n", "cannot be handed over", True),
    ("[user]\n\temail = a@b\n\tname = " + "x" * 400 + "\n", "too long", True),
    ("[user]\n\temail = a@b\n\tname = " + "x" * 200000 + "\n", "could not read", True),
])
def test_both_or_nothing_with_the_reason(env: dict, text: str, why: str, fault: bool) -> None:
    settings(env, text)
    who = read()
    assert why in who.why and who.fault is fault and who.text == ""


def test_an_included_file_can_neither_block_a_start_nor_write(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    settings(env, BOTH + "[include]\n\tpath = more\n")
    target = env["tmp"] / "target"
    settings(env, f"[trace2]\n\tnormalTarget = {target}\n\teventTarget = {target}\n\tperfTarget = {target}\n", "more")
    assert read().text and not target.exists()
    (env["home"] / "more").unlink()
    os.mkfifo(env["home"] / "more")
    monkeypatch.setattr(ID, "TIMEOUT", 0.5)
    began = time.monotonic()
    who = read()
    assert "in time" in who.why and who.fault and time.monotonic() - began < 10


def test_no_git_on_the_host_is_no_fault(env: dict) -> None:
    who = read(environ={"HOME": str(env["home"]), "PATH": "/nowhere"})
    assert who.why and not who.fault


# --- the file, as git in a box reads it --------------------------------------------

def test_only_the_two_values_reach_the_file_and_survive_the_quoting(env: dict) -> None:
    name = 'Ann "A" \\ Öther; #1'
    settings(env, "[user]\n\tname = \"Ann \\\"A\\\" \\\\ Öther; #1\"\n\temail = ann@example.org\n\tsigningKey = KEY\n"
                  "[credential]\n\thelper = store\n[alias]\n\tst = !evil\n[commit]\n\tgpgSign = true\n")
    text = read().text
    assert not any(word in text for word in ("KEY", "store", "evil", "gpg"))
    file = env["tmp"] / "gitconfig"
    file.write_text(text)
    out = git(env, env["tmp"], "config", "user.name", GIT_CONFIG_SYSTEM=str(file))
    assert out.stdout == name + "\n"


def test_a_commit_carries_it_and_a_name_in_the_project_comes_first(env: dict) -> None:
    settings(env, BOTH)
    file = env["tmp"] / "gitconfig"
    file.write_text(read().text)
    repo = env["tmp"] / "repo"
    git(env, env["tmp"], "init", "--quiet", str(repo))

    def author() -> str:
        done = git(env, repo, "commit", "--quiet", "--allow-empty", "-m", "x", GIT_CONFIG_SYSTEM=str(file))
        assert done.returncode == 0, done.stderr
        return git(env, repo, "log", "-1", "--format=%an <%ae>").stdout.strip()

    assert author() == "Ann Other <ann@example.org>"
    (env["tmp"] / "boxhome" / ".gitconfig").write_text("[user]\n\tname = Home\n")
    assert author() == "Home <ann@example.org>"
    git(env, repo, "config", "user.name", "Project")
    assert author() == "Project <ann@example.org>"


# --- the box ----------------------------------------------------------------------

def launch(env: dict, **kw: Any):
    cfg = C.effective({"mounts": {"workdir": "/work"}}, str(env["proj"]))
    return build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="",
                         environ={"HOME": str(env["home"]), "PATH": "/usr/bin"}, user="u", **kw)


def test_the_box_and_the_box_of_a_job_get_the_file(env: dict) -> None:
    text = ID.Identity("Ann", "a@example.org").text
    for more in ({}, {"job": True, "pass_env": False}):
        got = launch(env, identity=text, **more)
        assert IN_BOX in got.box_argv                       # all that a job keeps
        write_info(got)
        write_info(got)                                     # a second box with the same values
        assert (got.info_dir / "info" / "gitconfig").read_text() == text
        assert "which walls gives git in this box" in " ".join(got.info_text.split()) and "Ann" not in got.info_text
    other = launch(env, identity=ID.Identity("Bob", "b@example.org").text)
    write_info(other)
    assert other.info_dir != launch(env, identity=text).info_dir


def test_without_an_identity_a_box_is_as_before(env: dict) -> None:
    got = launch(env)
    write_info(got)
    assert not any("GIT_CONFIG" in a for a in got.argv) and not (got.info_dir / "info" / "gitconfig").exists()
    assert "Set user.name and user.email in the project" in " ".join(got.info_text.split())
    assert got.info_dir == I.folder_for(got.info_dir.parent, got.info_text, True)


def dry_run() -> str:
    out = CliRunner().invoke(walls, ["run", "--workdir", "/work", "--dry-run"])
    assert out.exit_code == 0, out.output
    return out.output


def test_walls_hands_it_over_unless_it_is_off_and_warns_about_a_fault_only(env: dict) -> None:
    assert IN_BOX not in dry_run() and "name and email:" not in dry_run()      # none set: nothing is said
    settings(env, BOTH)
    assert IN_BOX in dry_run()
    C.save_raw({"git": {"identity": False}})
    assert IN_BOX not in dry_run()
    C.save_raw({})
    settings(env, "[user\n")
    assert IN_BOX not in dry_run() and "does not have your name and email" in dry_run()


def test_doctor_says_what_a_commit_is_made_as_or_why_not(env: dict) -> None:
    def said(raw: dict) -> Any:
        return P._identity_check(C.effective(raw, str(env["proj"])), env["proj"])

    assert said({})[0] is None and "user.name and user.email are not set" in said({})[1]
    settings(env, BOTH)
    assert said({}) == (True, "git in a box: commits are made as Ann Other <ann@example.org>")
    assert "git.identity is off" in said({"git": {"identity": False}})[1]


def test_doctor_names_variables_that_come_before_every_name(env: dict) -> None:
    def said(**raw: Any) -> Any:
        return P._identity_overridden(C.effective(raw, str(env["proj"])))

    assert said() is None
    listed = {"env_pass": ["TERM", "GIT_AUTHOR_NAME", "GIT_COMMITTER_EMAIL"]}
    assert "walls config remove shell.env_pass GIT_AUTHOR_NAME GIT_COMMITTER_EMAIL (" in said(shell=listed)
    assert said(shell=listed, git={"identity": False}) is None          # then they are the way to do it


def test_turning_it_on_is_said_to_show_the_name(env: dict) -> None:
    assert C.DEFAULTS["git"]["identity"] is True and S.SETTINGS["git.identity"].menu is False
    assert "name and email" in (S.loosens("git.identity", False, True) or "")
    assert S.loosens("git.identity", True, False) is None
