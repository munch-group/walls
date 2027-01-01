"""Read-only GitHub in `walls permissions`, and the check of a change of the settings (`walls.ghstate`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import ghread as G
from walls import ghstate as GS
from walls import launch as L
from walls import menu as M
from walls import relay as R
from walls.cli import walls

GITHUB = ("github.com:443", "api.github.com:443", "codeload.github.com:443")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    """A folder to wall under the relay, and a ``gh`` with a login on the host."""
    home, proj, tools = tmp_path / "home", tmp_path / "shared" / "proj", tmp_path / "tools"
    for d in (home / ".config" / "gh", proj, tools):
        d.mkdir(parents=True)
    (tools / "gh").write_text("#!/bin/sh\necho ran >> " + str(tmp_path / "ran") + "\n")
    (tools / "gh").chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setenv("COLUMNS", "10000")
    for name in ("WALLS_BOX", "GH_CONFIG_DIR", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(M, "WRAP_MAX", 10000)
    monkeypatch.chdir(proj)
    settings(apptainer={"network": "relay"}, github={"login": "alice"})
    return {"home": home, "proj": proj, "tmp": tmp_path}


def settings(folder: Dict[str, Any] | None = None, **tables: Any) -> None:
    """Write the config file: *tables* for all folders, *folder* for the current one."""
    raw: Dict[str, Any] = dict(tables)
    if folder:
        raw["folders"] = {C.folder_key(os.getcwd()): folder}
    C.save_raw(raw)


def own() -> Dict[str, Any]:
    return C.load_raw().get("folders", {}).get(C.folder_key(os.getcwd()), {})


def run(*args: str, input: str = "") -> Any:
    return CliRunner().invoke(walls, list(args), input=input)


def menu(*labels: str) -> str:
    """Go through the menu: a label is the row that holds it on the last screen shown, ``=text`` is typed as it is."""
    answers: List[str] = []
    for label in labels:
        if label.startswith("="):
            answers.append(label[1:])
            continue
        out = run("permissions", input="".join(a + "\n" for a in answers)).output
        rows = [ln for ln in out[out.rindex("\n---"):].splitlines() if label in ln and ln.strip()[:1].isdigit()]
        assert rows, f"no row {label!r} in\n{out[out.rindex(chr(10) + '---') - 60:]}"
        answers.append(rows[0].split(".")[0].strip())
    done = run("permissions", input="".join(a + "\n" for a in answers))
    assert done.exit_code == 0, done.output
    return done.output


PUBLIC, OWN, LIST = M.GITHUB_MODES["public"], M.GITHUB_MODES["own"], M.GITHUB_MODES["list"]


# --- the check --------------------------------------------------------------------

def now(mode: str, **kw: Any) -> List[str]:
    """The settings in the way of *mode* in the current folder."""
    return [o.key for o in GS.look(C.effective(C.load_raw(), os.getcwd()), os.getcwd(), mode, **kw).obstacles]


def test_nothing_is_in_the_way_of_a_setup_that_is_right(env: dict) -> None:
    assert [now(m) for m in GS.MODES] == [[], [], []]
    assert not (env["tmp"] / "ran").exists()                       # gh is looked for, not run


def test_each_obstacle_by_mode(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    home, relay = env["home"], {"network": "relay"}
    login = {"login": "alice"}
    for tables, everywhere, with_login in (
            ({"apptainer": {"network": "host"}, "github": login}, [], ["apptainer.network"]),
            ({"apptainer": {"network": "none"}, "github": login}, [], ["apptainer.network"]),
            ({"apptainer": {**relay, "private_pid": False}, "github": login}, ["apptainer.private_pid"], []),
            ({"apptainer": relay, "github": login, "network": {"allow": ["github.com:443", "1.2.3.4:443"]}},
             ["network.allow"], []),
            ({"apptainer": relay, "github": login, "network": {"allow": [f"{G.RAW}:443", f"{G.ASSETS}:443"]}}, [], []),
            ({"apptainer": relay, "github": login, "shell": {"env_pass": ["GH_TOKEN"]}}, ["shell.env_pass"], []),
            ({"apptainer": relay, "github": login, "mounts": {"ro": [str(home / ".config")]}}, [], ["mounts.ro"]),
            ({"apptainer": relay, "github": login, "mounts": {"ro": ["/gone/a"], "rw": ["/gone/b"]}},
             ["mounts.rw", "mounts.ro"], []),
            ({"apptainer": relay, "github": {**login, "token_file": "/gone/token"}}, [], ["github.token_file"]),
            ({"apptainer": relay}, [], ["github.login"]),
            ({"apptainer": relay, "github": login, "mounts": {"rw": [str(env["tmp"] / "tools")]}}, [], [""])):
        settings(**tables)
        assert now("public") == everywhere, tables
        assert now("own") == now("list") == everywhere + with_login, tables
        if not tables.get("github", {}).get("token_file") and tables != {"apptainer": relay}:      # set for the folder
            settings({k: v for k, v in tables.items() if k != "github"}, github=login)
            assert now("own") == everywhere + with_login, tables
    settings(apptainer=relay, github=login)
    assert now("own", environ={"HOME": str(home), "PATH": "/nowhere"}) == [""] and now("public") == []
    monkeypatch.setattr(G, "OPENSSL", "/nowhere/openssl")
    assert now("public") == now("own") == [""]


def test_the_start_says_the_first_obstacle(env: dict) -> None:
    raw = {"apptainer": {"network": "relay"}, "github": {"read": "own", "login": "alice"},
           "network": {"allow": ["github.com:443"]}, "shell": {"env_pass": ["GH_TOKEN"]},
           "mounts": {"workdir": "/work"}}
    first = GS.look(C.effective(raw, os.getcwd()), os.getcwd()).obstacles[0]
    with pytest.raises(L.LaunchError) as exc:
        L.build_command(C.effective(raw, os.getcwd()), env["proj"], apptainer="apptainer", aliases=[], host_prompt="",
                        net_bin="/b", net_run="/r")
    assert str(exc.value) == first.said


def test_a_gh_in_a_folder_that_was_walled_is_in_the_way(env: dict) -> None:
    from walls import walled as W

    W.add(str(env["tmp"] / "tools"), "folder")
    found = GS.look(C.effective(C.load_raw(), os.getcwd()), os.getcwd(), "own").obstacles
    assert ["which a box can write to" in o.short for o in found] == [True]


# --- typed commands ----------------------------------------------------------------

def test_a_command_after_which_boxes_do_not_start_is_refused(env: dict) -> None:
    assert run("config", "set", "github.read", "own").exit_code == 0
    before = C.load_raw()
    for args in (("net", "allow", "github.com", "--yes"), ("net", "allow", "github.com"),
                 ("config", "add", "network.allow", "140.82.121.4:443"), ("config", "add", "shell.env_pass", "GH_TOKEN"),
                 ("config", "set", "apptainer.network", "host"), ("config", "set", "apptainer.network", "none"),
                 ("config", "add", "mounts.ro", str(env["home"] / ".config"))):
        out = run(*args)
        assert out.exit_code != 0 and "a box would not start afterwards" in out.output, args
        assert C.load_raw() == before and "Allow it?" not in out.output
    # what is not in the way, and with public no login to protect and no need for the relay
    assert run("net", "allow", "raw.githubusercontent.com", "--yes").exit_code == 0
    assert run("config", "set", "github.read", "public").exit_code == 0
    assert run("config", "add", "mounts.ro", str(env["home"] / ".config")).exit_code == 0
    assert run("config", "set", "github.read", "own").exit_code != 0
    assert run("config", "set", "apptainer.network", "host").exit_code == 0


def test_turning_it_on_with_a_github_host_on_the_list_is_refused_and_off_never(env: dict) -> None:
    settings(apptainer={"network": "relay"}, github={"read": "own"}, network={"allow": list(GITHUB)})
    assert run("config", "set", "github.read", "public").exit_code != 0
    # one of several obstacles taken away, and a change that has nothing to do with it
    assert run("net", "remove", "github.com", "--global").exit_code == 0
    assert run("net", "allow", "pypi.org").exit_code == 0
    assert run("config", "set", "github.read", "off").exit_code == 0
    assert run("net", "allow", "github.com", "--yes").exit_code == 0
    back = run("config", "unset", "github.read")                    # back to what holds for all folders: own
    assert back.exit_code != 0 and own()["github"]["read"] == "off"


def test_a_change_is_not_refused_while_public_is_not_in_force(env: dict) -> None:
    settings({"github": {"read": "public"}}, apptainer={"network": "none"})
    out = run("config", "add", "network.allow", GITHUB[0])          # the box starts, without read-only GitHub
    assert out.exit_code == 0 and own()["network"]["allow"] == [GITHUB[0]]
    out = run("config", "set", "apptainer.network", "relay")        # brings it into force, and would stop the box
    assert out.exit_code != 0 and "github.com:443" in out.output


def test_the_order_of_the_docs_works_and_the_account_is_left_to_the_start(env: dict) -> None:
    settings(apptainer={"network": "relay"})
    assert run("config", "set", "github.read", "own", "--global").exit_code == 0
    assert run("config", "set", "github.login", "alice", "--global").exit_code == 0


def test_a_change_for_all_folders_names_the_folders_it_stops(env: dict) -> None:
    settings({"github": {"read": "public"}}, apptainer={"network": "relay"})
    out = run("net", "allow", "github.com", "--yes", "--global")
    assert out.exit_code == 0 and f"Warning: a box in {C.folder_key(env['proj'])}" in out.output
    settings({"network": {"allow": ["github.com:443"]}}, apptainer={"network": "relay"})
    out = run("config", "set", "github.read", "public", "--global")
    assert out.exit_code == 0 and "will not start: github.read is on, and network.allow has github.com" in out.output
    settings(apptainer={"network": "relay"}, network={"allow": ["github.com:443"]})
    assert run("config", "set", "github.read", "public", "--global").exit_code != 0


def test_a_list_can_be_set_empty(env: dict) -> None:
    settings(apptainer={"network": "relay"}, github={"repos": ["lab/*"]})
    assert run("config", "set", "github.repos", "--empty").exit_code == 0
    assert own()["github"]["repos"] == [] and C.effective(C.load_raw(), os.getcwd())["github"]["repos"] == []
    for args in (("github.repos",), ("github.repos", "--empty", "a/b"), ("github.read", "--empty")):
        assert run("config", "set", *args).exit_code != 0, args


# --- the menu ----------------------------------------------------------------------

def test_the_first_screen_says_what_is_read(env: dict) -> None:
    login = {"login": "alice"}
    for github, more, said in (
            ({}, {}, "off"), ({"read": "public"}, {}, "public repositories"),
            ({"read": "public"}, {"apptainer": {"network": "host"}}, "public repositories, not in force"),
            ({"read": "own"}, {}, "your own repositories"),
            ({"read": "own", "public": True}, {}, "your own repositories, and public ones"),
            ({"read": "list"}, {}, "no repository listed"),
            ({"read": "list", "repos": ["a/b", "c/*", "d/e"]}, {}, "a/b, c/* and 1 more"),
            ({"read": "own"}, {"network": {"allow": ["github.com:443"]}}, "on, but a box does not start")):
        settings(**{"apptainer": {"network": "relay"}, **more}, github={**login, **github})
        assert f"GitHub       {said}" in menu(), said


def test_choosing_a_mode_asks_and_writes_the_mode_only(env: dict) -> None:
    said = menu("GitHub", PUBLIC, "=no")
    assert "any public repository on GitHub, without a login" in said and "Nothing can be uploaded" in said
    assert "strangers" in said and own() == {}
    menu("GitHub", PUBLIC, "=yes")
    assert own() == {"github": {"read": "public"}}
    said = menu("GitHub", OWN, "=yes")
    assert "the repositories of the account alice" in said and "everything your login can read" in said
    assert own() == {"github": {"read": "own"}}
    menu("GitHub", "Off")
    assert own() == {"github": {"read": "off"}}                     # written, never unset
    assert not (env["tmp"] / "ran").exists()


def test_public_without_the_relay_can_be_chosen_and_is_said_to_have_no_effect(env: dict) -> None:
    settings(apptainer={"network": "host"}, github={"login": "alice"})
    said = menu("GitHub")
    assert said.count("cannot be chosen now") == 2                  # the two with a login
    said = menu("GitHub", PUBLIC, "=yes")
    assert "No effect yet" in said and own()["github"]["read"] == "public" and "Not in force now" in said
    # limiting the network brings it into force, which is asked for where nothing was asked before
    said = menu("Network", "Only the hosts on the list", "=")
    assert "any public repository on GitHub" in said and "apptainer" not in own()
    menu("Network", "Only the hosts on the list", "=yes")
    assert own()["apptainer"]["network"] == "relay"


def test_a_mode_with_something_in_the_way_cannot_be_chosen(env: dict) -> None:
    settings({"shell": {"env_pass": ["GH_TOKEN"]}}, apptainer={"network": "relay"}, network={"allow": ["1.2.3.4:443"]})
    said = menu("GitHub")
    rows = [ln.strip() for ln in said.splitlines() if "( )" in ln]
    assert len(rows) == 3 and all(ln.startswith("( )") and "cannot be chosen now" in ln for ln in rows), rows
    assert "GH_TOKEN" in said and "Change it on the screen Variables." in said
    assert "1.2.3.4:443" in said and M.GITHUB_PAGE in said           # set for all folders: the page has the command
    assert "which GitHub account your login belongs to" in said
    assert "walls config" not in said and "walls net" not in said


def test_turning_it_off_is_always_possible_and_reset_is_checked(env: dict) -> None:
    settings({"github": {"read": "public"}, "network": {"allow": ["github.com:443"]}},
             apptainer={"network": "relay"}, github={"read": "own", "login": "alice"})
    said = menu("GitHub")
    assert "A box does not start now" in said
    said = menu("GitHub", "Reset to the value")
    assert "Not changed" in said and own()["github"]["read"] == "public"
    menu("GitHub", "Off")
    assert own()["github"]["read"] == "off"
    settings({"github": {"read": "off"}}, apptainer={"network": "relay"}, github={"read": "own", "login": "alice"})
    said = menu("GitHub", "Reset to the value", "=")
    assert "the repositories of the account alice" in said and own()["github"]["read"] == "off"
    menu("GitHub", "Reset to the value", "=yes")
    assert own() == {}


def test_the_rest_of_the_menu_cannot_break_it(env: dict) -> None:
    settings({"github": {"read": "own"}}, apptainer={"network": "relay"}, github={"login": "alice"})
    before = C.load_raw()
    for keys in (("Network", "Edit the list", "Add another host", "=github.com"),
                 ("Network", "Same network as this machine"), ("Network", "No network"),
                 ("Variables", "Add a variable", "=GITHUB_TOKEN"),
                 ("Folders", "Add a folder a box can read", "=" + str(env["home"] / ".config")),
                 ("Folders", "Add a folder a box can write", "=" + str(env["tmp"] / "tools"))):
        said = menu(*keys)
        assert "Not changed. GitHub is on" in said and "turn GitHub off first" in said, keys
        assert C.load_raw() == before, keys
    menu("Network", "Edit the list", "Add another host", f"={G.RAW}", "=yes")
    assert own()["network"]["allow"] == [f"{G.RAW}:443"]


def test_taking_away_the_last_obstacle_asks_and_one_of_two_does_not(env: dict) -> None:
    settings({"github": {"read": "public"}, "network": {"allow": ["github.com:443", "api.github.com:443"]},
              "mounts": {"ro": ["/gone/a", "/gone/b"]}}, apptainer={"network": "relay"})
    menu("Folders", "/gone/a")
    assert own()["mounts"]["ro"] == ["/gone/b"]
    menu("Network", "Edit the list", "[x] api.github.com")
    assert own()["network"]["allow"] == ["github.com:443"]
    menu("Folders", "/gone/b")
    said = menu("Network", "Edit the list", "[x] github.com", "=")
    assert "GitHub is on for this folder, and comes into force by this change." in said
    assert own()["network"]["allow"] == ["github.com:443"]
    menu("Network", "Edit the list", "[x] github.com", "=yes")
    assert not own().get("network", {}).get("allow")


def test_the_list_of_repositories(env: dict) -> None:
    settings(apptainer={"network": "relay"}, github={"login": "alice", "read": "list", "repos": ["lab/*", "bob/tool"]})
    said = menu("GitHub", "The list of repositories")
    assert "[x] lab/*   set for all folders" in said and "A change here makes a list of its own" in said
    said = menu("GitHub", "The list of repositories", "lab/*")       # an inherited one can be unticked
    assert own()["github"]["repos"] == ["bob/tool"] and "[ ] lab/*   removed just now" in said
    assert C.load_raw()["github"]["repos"] == ["lab/*", "bob/tool"]
    said = menu("GitHub", "The list of repositories")
    assert "[ ] lab/*   on the list for all folders" in said and "in place of the one for all folders" in said
    menu("GitHub", "The list of repositories", "bob/tool")
    assert own()["github"]["repos"] == [] and "none: no repository" in menu("GitHub", "The list of repositories")
    assert "no repository listed" in menu()
    said = menu("GitHub", "The list of repositories", "Add a repository", "=nonsense", "=me/new", "=yes")
    assert "is not owner/name" in said and own()["github"]["repos"] == ["me/new"]
    said = menu("GitHub", "The list of repositories", "Reset to the value", "=yes")
    assert "github" not in own()


def test_the_switch_for_public_repositories_is_there_with_a_login_only(env: dict) -> None:
    from walls import settings as S

    label = S.SETTINGS["github.public"].label
    assert label not in menu("GitHub")
    settings({"github": {"read": "own"}}, apptainer={"network": "relay"}, github={"login": "alice"})
    menu("GitHub", label, "=yes")
    assert own()["github"] == {"read": "own", "public": True}


# --- GitHub on the list of hosts -----------------------------------------------------------

def test_a_host_of_github_on_the_list_is_one_added_by_hand(env: dict) -> None:
    hosts = ("Network", "Edit the list")
    assert "] github" not in menu(*hosts) and "github.com" not in run("net", "list").output
    settings(apptainer={"network": "relay"}, network={"allow": [f"{G.RAW}:443", f"{G.ASSETS}:443"]})
    said = menu(*hosts)
    assert f"[x] {G.RAW}   added by hand" in said and "] github" not in said
    listed = run("net", "list").output
    assert "in no preset (added by hand):" in listed and G.RAW in listed and "github (" not in listed
    settings(apptainer={"network": "relay"}, network={"allow": ["github.com:443"]})
    assert "[x] github.com   added by hand" in menu(*hosts) and "github.com:443" in run("net", "list").output


def test_a_box_that_asked_for_github_leads_to_the_screen(env: dict) -> None:
    log = R.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"time": "t", "folder": C.folder_key(env["proj"]), "target": f"{G.RAW}:443", "status": 403,
                               "reason": R.NOT_LISTED}) + "\n")
    said = menu("Network", "Edit the list")
    assert "A box asked for GitHub" in said and G.RAW not in said
    assert "walls config set github.read public" in run("net", "log", "--summary").output


def test_the_box_is_told_how_github_can_be_turned_on(env: dict) -> None:
    from walls import info as I

    base = dict(folder="/w", folder_in_box="/w", rw=[], parents_empty=False, ro=[], home_in_box="/home/u",
                network="relay", allow=[], slurm=False, private_pid=True, image="i", version="0")
    text = I.render(I.Facts(**base, github_offered=True))
    assert "walls config set github.read public" in text and "net allow github" not in text and text.isascii()


def test_check_says_when_a_box_can_upload(env: dict) -> None:
    from walls import provision as P

    def said() -> List[str]:
        return [c.line for c in P.run_checks(C.effective(C.load_raw(), os.getcwd()), env["proj"]) if "upload" in c.line]

    assert not said()
    settings(apptainer={"network": "relay"}, network={"allow": ["github.com:443"]})
    assert len(said()) == 1 and "walls config set github.read public" in said()[0]


@pytest.mark.parametrize("name", ["hosts.yml", "config.yml"])
def test_a_file_of_gh_that_leads_where_a_box_can_write_is_an_obstacle(env: dict, name: str) -> None:
    (env["proj"] / name).write_text("fake")
    (env["home"] / ".config" / "gh" / name).symlink_to(env["proj"] / name)
    cfg = C.effective(C.load_raw(), os.getcwd())
    said = [o.said for o in GS.look(cfg, os.getcwd(), "own").obstacles]
    assert any(f"gh's file {name}" in s and "which a box can write to" in s for s in said), said


def test_a_link_on_the_way_to_gh_counts_also_when_it_leads_out_again(env: dict) -> None:
    planted = env["proj"] / "gh"
    planted.symlink_to(env["tmp"] / "tools" / "gh")
    settings(apptainer={"network": "relay"}, github={"login": "alice", "gh": str(planted)})
    cfg = C.effective(C.load_raw(), os.getcwd())
    said = [o.said for o in GS.look(cfg, os.getcwd(), "own").obstacles]
    assert any("the gh that gives the GitHub login" in s for s in said), said


def test_the_gh_that_comes_with_walls_is_used_and_put_into_the_box(env, monkeypatch) -> None:
    from walls import hostenv

    prefix = env["tmp"] / "walls-env"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "conda-meta").mkdir()
    for name in ("git", "gh", "ss"):
        (prefix / "bin" / name).write_text("#!/bin/sh\n")
        (prefix / "bin" / name).chmod(0o755)
    monkeypatch.setattr(hostenv.sys, "prefix", str(prefix))

    def box(read: str, job: bool = False) -> str:
        cfg = C.effective({"apptainer": {"network": "relay"}, "github": {"read": read, "login": "alice"}}, os.getcwd())
        cfg["mounts"]["workdir"] = "/work"
        launch = L.build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="", user="u", job=job)
        return " ".join(launch.argv) + launch.rcfile_text

    bind = f"{prefix}/bin/gh:/walls/gh/gh:ro"
    assert hostenv.own_program("gh") is None and bind not in box("own")          # walls is no conda package there
    (prefix / "conda-meta" / "walls-0.9.0-py_0.json").write_text("{}")
    assert hostenv.find("git") == str(prefix / "bin" / "git") and hostenv.own_program("ss") is None
    assert G.login_source(C.effective({}), dict(os.environ))[0]["gh"] == str(prefix / "bin" / "gh")
    assert bind in box("own") and box("own").count("/walls/gh") == 2             # the mount, and PATH
    assert bind in box("public") and "/walls/gh" not in box("off") and "/walls/gh" not in box("own", job=True)
    (prefix / "bin" / "git").unlink()
    assert hostenv.find("git") != str(prefix / "bin" / "git")
