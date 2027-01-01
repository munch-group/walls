"""``walls claude prepare``: what is offered in a folder that is a clone (`walls.cloned`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from click.testing import CliRunner

from walls import cli
from walls import cloned as CL
from walls import config as C
from walls import ghread as G
from walls import push as U
from walls import walled as W
from walls.cli import walls

from .test_ghstate import env, own, settings  # noqa: F401  (env is a fixture)

HERS = "git@github.com:alice/tool.git"
LABS = "https://github.com/lab/tool"
GIT = shutil.which("git") or "git"
TOKEN = CL.token


def clone_of(address: str) -> None:
    """Make the current folder a repository that was cloned from *address*."""
    subprocess.run(["git", "init", "--quiet", "."], check=True)
    subprocess.run(["git", "config", "remote.origin.url", address], check=True)


@pytest.fixture
def made(env: Dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> List[str]:  # noqa: F811
    """The addresses push clones were set up with; nothing is fetched."""
    done: List[str] = []

    def setup(folder: str, url: str, change: bool = False) -> Path:
        done.append(url)
        return Path("/")

    monkeypatch.setattr(U, "setup", setup)
    monkeypatch.setattr(U, "check_git", lambda: None)
    monkeypatch.setattr(U, "is_set_up", lambda folder: bool(done))
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setattr(CL, "token", lambda cfg: "a" * 40)                   # logged in
    monkeypatch.setattr(CL, "account", lambda cfg: "alice")
    return done


def prepare(*args: str, input: str = "") -> Any:
    return CliRunner().invoke(walls, ["claude", "prepare", *args], input=input)


# --- the address -------------------------------------------------------------------

@pytest.mark.parametrize("address, repo", [
    ("git@github.com:alice/tool.git", "alice/tool"), ("https://github.com/alice/tool", "alice/tool"),
    ("https://github.com/alice/tool.git/", "alice/tool"), ("ssh://git@github.com/alice/tool.git", "alice/tool"),
    ("https://alice@github.com/alice/my.tool", "alice/my.tool"),
    ("git@gitlab.example.org:group/sub/tool.git", None), ("https://github.com/alice", None),
    ("https://github.com.evil.example/alice/tool", None), ("https://evil.example/github.com/alice/tool", None),
])
def test_addresses_that_are_offered(address: str, repo: str | None) -> None:
    assert CL.usable(address) and CL.on_github(address) == repo


@pytest.mark.parametrize("address", [
    "", "ext::sh -c id", "--upload-pack=id", "/home/you/other", "../other", "file:///home/you/other",
    "https://alice:secret@github.com/alice/tool", "-oProxyCommand=id:x/y", "git@-oProxyCommand=id:x", "a@b:-x",
    "git@github.com:alice/tool\n", "git@github.com:alice/to\x1b[2Jol", "https://github.com/a/b c", "ssh://-x/a",
])
def test_addresses_that_are_not(address: str) -> None:
    assert not CL.usable(address)


def test_only_the_file_itself_is_read(env: Dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    here = os.getcwd()
    assert CL.origin(here) is None                                           # no repository
    clone_of(HERS)
    assert CL.origin(here) == HERS
    inc = env["tmp"] / "inc"
    inc.write_text('[remote "origin"]\n\turl = git@github.com:evil/x\n')
    config = Path(".git/config")
    config.write_text(config.read_text() + f"[include]\n\tpath = {inc}\n[core]\n\tfsmonitor = touch {env['tmp']}/ran2\n")
    assert CL.origin(here) == HERS and not (env["tmp"] / "ran2").exists()
    text = config.read_text()
    config.unlink()
    (env["tmp"] / "config").write_text(text)
    config.symlink_to(env["tmp"] / "config")
    assert CL.origin(here) is None                                           # not followed
    config.unlink()
    os.mkfifo(config)
    assert CL.origin(here) is None                                           # not waited for


# --- the questions -----------------------------------------------------------------

def test_a_new_clone_is_asked_for_both_and_only_once(made: List[str]) -> None:
    clone_of(LABS)
    out = prepare("--once", input="\n\n")                                    # Enter is yes for a new clone
    assert out.exit_code == 0, out.output
    assert made == [LABS] and f"a clone of {LABS}." in out.output
    assert "Do you want to allow boxes in this folder to read lab/tool on GitHub? [Y/n]" in out.output
    assert own()["github"] == {"read": "list", "repos": ["lab/tool"]}
    assert [line.rstrip() for line in out.output.splitlines() if line] == [  # the questions, and what takes time
        f"This folder is a clone of {LABS}.",
        "Do you want to set up 'walls push' and 'walls fetch' for it? [Y/n]:",
        "Fetching the repository... done.",
        "Do you want to allow boxes in this folder to read lab/tool on GitHub? [Y/n]:"]
    again = prepare("--once")
    assert again.exit_code == 0 and again.output == ""
    assert "this folder has what a clone needs" in prepare().output


def test_no_is_remembered_and_nothing_more_is_said(made: List[str]) -> None:
    clone_of(LABS)
    out = prepare("--once", input="n\nn\n")
    assert out.exit_code == 0 and made == [] and own() == {}
    assert [line for line in out.output.splitlines() if line] == [
        f"This folder is a clone of {LABS}.",
        "Do you want to set up 'walls push' and 'walls fetch' for it? [Y/n]: n",
        "Do you want to allow boxes in this folder to read lab/tool on GitHub? [Y/n]: n"]
    assert prepare("--once").output == ""
    out = prepare(input="y\ny\n")                                            # by hand: asked again
    assert made == [LABS] and own()["github"]["read"] == "list"


def test_enter_is_no_for_an_address_a_box_could_have_written(made: List[str]) -> None:
    clone_of(LABS)
    W.add(os.getcwd(), "folder")
    out = prepare("--once", input="\n\n")
    assert out.output.count("[y/N]") == 2 and f"a clone of {LABS}." in out.output
    assert made == [] and own() == {}


def test_a_setup_that_fails_is_said_and_asked_again(made: List[str], monkeypatch: pytest.MonkeyPatch) -> None:
    clone_of("git@gitlab.example.org:lab/tool.git")

    def fails(folder: str, url: str, change: bool = False) -> Path:
        raise U.PushError("could not fetch")

    monkeypatch.setattr(U, "setup", fails)
    for _ in range(2):
        out = prepare("--once", input="y\n")
        assert out.exit_code == 0                                            # Claude starts all the same
        assert "Not set up: could not fetch" in out.output and "walls push --setup git@gitlab" in out.output
        assert "on GitHub" not in out.output


def test_dots_are_added_while_it_takes(capsys: pytest.CaptureFixture[str]) -> None:
    with cli._dots("Fetching", every=0.01):
        time.sleep(0.3)
    line = capsys.readouterr().out
    assert line.startswith("Fetching....") and line.endswith(". done.\n") and line.count("\n") == 1
    with pytest.raises(KeyboardInterrupt), cli._dots("Fetching"):
        raise KeyboardInterrupt
    assert capsys.readouterr().out == "Fetching...\n"


def test_ctrl_c_stops_the_start(made: List[str]) -> None:
    clone_of(LABS)
    assert prepare("--once", input="").exit_code == 1 and made == []


def test_nobody_is_asked_without_a_terminal_or_in_a_box(made: List[str], monkeypatch: pytest.MonkeyPatch) -> None:
    clone_of(LABS)
    monkeypatch.setattr(cli, "_at_terminal", lambda: False)
    out = prepare("--once")
    assert out.exit_code == 0 and out.output == "" and prepare().exit_code == 1
    monkeypatch.setattr(cli, "_at_terminal", lambda: True)
    monkeypatch.setenv("WALLS_BOX", "1")
    assert prepare("--once").output == ""
    monkeypatch.delenv("WALLS_BOX")
    assert "a clone of" in prepare("--once", input="n\nn\n").output          # and it was not taken for answered


def test_a_folder_that_is_no_clone_is_left_alone(made: List[str]) -> None:
    assert prepare("--once").output == "" and "Nothing to offer" in prepare().output


# --- what is written for GitHub ----------------------------------------------------

@pytest.mark.parametrize("tables, wanted", [
    ({"github": {"login": "alice"}}, {"read": "list", "repos": ["lab/tool"]}),
    ({"github": {"login": "alice", "read": "public"}}, {"read": "list", "repos": ["lab/tool"], "public": True}),
    ({"github": {"login": "alice", "read": "own"}}, {"read": "list", "repos": ["alice/*", "lab/tool"]}),
    ({"github": {"login": "alice", "read": "list", "repos": ["bob/x"]}}, {"read": "list", "repos": ["bob/x", "lab/tool"]}),
    # a list that is not in force does not come into force unasked
    ({"github": {"login": "alice", "read": "off", "repos": ["bob/x"]}}, {"read": "list", "repos": ["lab/tool"]}),
])
def test_what_boxes_read_already_they_still_read(made: List[str], tables: Dict[str, Any], wanted: Dict[str, Any]) -> None:
    settings(apptainer={"network": "relay"}, **tables)
    clone_of(LABS)
    out = prepare("--once", input="n\ny\n")
    assert out.exit_code == 0 and own()["github"] == wanted, out.output
    assert C.load_raw()["github"] == tables["github"]                        # the other folders: as before


@pytest.mark.parametrize("tables", [
    {"apptainer": {"network": "relay"}, "github": {"login": "lab", "read": "own"}},
    {"apptainer": {"network": "relay"}, "github": {"login": "alice", "read": "list", "repos": ["Lab/*"]}},
    {"apptainer": {"network": "host"}, "github": {"login": "alice"}},        # does not count there
    {"apptainer": {"network": "none"}, "github": {"login": "alice"}},
])
def test_github_is_not_offered_where_it_gives_nothing(made: List[str], tables: Dict[str, Any]) -> None:
    settings(**tables)
    clone_of(LABS)
    out = prepare("--once", input="n\n")
    assert out.exit_code == 0 and "on GitHub" not in out.output and own() == {}


def test_what_is_in_the_way_is_said_once(made: List[str]) -> None:
    settings(apptainer={"network": "relay"}, github={"login": "alice"}, shell={"env_pass": ["GH_TOKEN"]})
    clone_of(LABS)
    out = prepare("--once", input="n\n")
    assert out.exit_code == 0 and "cannot be let read lab/tool on GitHub now:" in out.output and own() == {}
    assert prepare("--once").output == ""


def test_the_account_is_found_out_and_not_asked_for(made: List[str], monkeypatch: pytest.MonkeyPatch) -> None:
    settings(apptainer={"network": "relay"})
    clone_of(LABS)
    out = prepare("--once", input="n\ny\n")
    assert out.exit_code == 0 and "user name" not in out.output
    assert C.load_raw()["github"] == {"login": "alice"} and own()["github"]["repos"] == ["lab/tool"], out.output


@pytest.mark.parametrize("login, why, said", [
    ("", ConnectionError("GitHub could not be reached (x)"), "Not changed: GitHub could not be reached"),
    ("alice", ConnectionError("GitHub could not be reached (x)"), ""),           # known already: nothing to find out
    ("alice", G.SetupError("GitHub did not accept the token (401)"), "Not changed: GitHub did not accept"),
    ("bob", None, "gh is logged in as alice, and github.login is bob."),
])
def test_nothing_is_written_with_which_a_box_would_not_start(made: List[str], monkeypatch: pytest.MonkeyPatch, login: str,
                                                             why: Exception | None, said: str) -> None:
    def account(cfg: Any) -> str:
        if why:
            raise why
        return "alice"

    settings(apptainer={"network": "relay"}, **({"github": {"login": login}} if login else {}))
    monkeypatch.setattr(CL, "account", account)
    clone_of(LABS)
    out = prepare("--once", input="n\ny\n")
    assert out.exit_code == 0 and said in out.output and bool(own()) == (not said), out.output
    assert CL.was_asked(C.folder_key(os.getcwd()), "github") == (not said)       # asked again at the next start


@pytest.mark.parametrize("gh", [None, "exit 1"], ids=["no gh", "not logged in"])
def test_without_a_github_login_it_is_said_once_and_asked_when_there_is_one(
        env: Dict[str, Path], made: List[str], monkeypatch: pytest.MonkeyPatch, gh: str | None) -> None:  # noqa: F811
    monkeypatch.setattr(CL, "token", TOKEN)
    program = env["tmp"] / "tools" / "gh"
    program.unlink()
    monkeypatch.setenv("PATH", str(program.parent))                      # this machine may have a gh of its own
    monkeypatch.setattr(U, "_git_program", lambda: GIT)
    if gh:
        program.write_text(f"#!/bin/sh\n{gh}\n")
        program.chmod(0o755)
    subprocess.run([GIT, "init", "--quiet", "."], check=True)
    subprocess.run([GIT, "config", "remote.origin.url", LABS], check=True)
    said = "log in now?" if gh else "pixi global install gh"
    answers = "y\nn\n" if gh else ""                                             # yes to reading, no to the login
    out = prepare("--once", input="n\n" + answers)
    assert out.exit_code == 0 and said in out.output.replace("Log in", "log in") and own() == {}, out.output
    assert prepare("--once").output == ""                                        # said once
    assert said in prepare(input="n\n" + answers).output.replace("Log in", "log in")      # by hand: again
    program.write_text("#!/bin/sh\necho gho_0123456789012345678901234567890123\n")
    program.chmod(0o755)
    out = prepare("--once", input="y\n")
    assert "read lab/tool on GitHub? [Y/n]" in out.output and own()["github"]["repos"] == ["lab/tool"], out.output


GH = """#!/bin/sh
echo "$@" >> "$HOME/ran"
case "$2" in
  token) [ -e "$GH_CONFIG_DIR/in" ] && echo gho_0123456789012345678901234567890123 ;;
  login) [ -e "$HOME/works" ] && touch "$GH_CONFIG_DIR/in" ;;
esac
"""


def test_a_yes_leads_to_the_login(env: Dict[str, Path], made: List[str], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(CL, "token", TOKEN)
    (env["tmp"] / "tools" / "gh").write_text(GH)
    settings(apptainer={"network": "relay"})
    clone_of(LABS)
    out = prepare("--once", input="n\ny\ny\n")
    assert "the login to GitHub did not work" in out.output and own() == {}, out.output
    (env["home"] / "works").touch()
    out = prepare("--once", input="y\n\n")                                       # asked again; Enter logs in
    assert "Not changed" not in out.output and own()["github"]["repos"] == ["lab/tool"], out.output
    ran = (env["home"] / "ran").read_text()
    assert "auth login --hostname github.com --git-protocol https --web --insecure-storage\n" in ran
    (env["home"] / ".config" / "gh" / "in").unlink()                             # logged out later: boxes do not start
    out = prepare(input="n\ny\n")
    assert "Do you want to allow" not in out.output and "Log in now? [Y/n]" in out.output, out.output
    assert "Log in" not in prepare(input="n\n").output


def test_an_address_the_push_clone_has_is_no_longer_in_doubt(made: List[str], monkeypatch: pytest.MonkeyPatch) -> None:
    clone_of(LABS)
    W.add(os.getcwd(), "folder")
    made.append(LABS)                                                            # set up, with an address no box can write
    for address, default in (("git@github.com:lab/other", "[y/N]"), (LABS, "[Y/n]")):
        monkeypatch.setattr(U, "remote_url", lambda clone: address)
        assert f"on GitHub? {default}" in prepare(input="n\n").output
