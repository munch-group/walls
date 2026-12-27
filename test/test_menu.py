"""walls permissions: every screen with typed answers (the numbered questions used where there is no terminal)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import presets as PR
from walls import relay as R
from walls import settings as S
from walls import walled as W
from walls import menu as menu_module
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.delenv("WALLS_BOX", raising=False)
    monkeypatch.chdir(proj)
    # what the screens say is tested unfolded (the paths of a test are long); the folding has tests of its own
    from walls import menu as M
    monkeypatch.setattr(M, "WRAP_MAX", 10000)
    monkeypatch.setenv("COLUMNS", "10000")
    return {"home": home, "proj": proj}


def menu(*answers: str):
    """Run the menu with one answer per question; it ends when the answers do."""
    return CliRunner().invoke(walls, ["permissions"], input="".join(a + "\n" for a in answers))


def cfg(folder="here") -> dict:
    """What holds for boxes of the current folder (the default), of *folder*, or (None) for all folders."""
    return C.effective(C.load_raw(), Path.cwd() if folder == "here" else folder)


def number(out: str, label: str, last: bool = True) -> str:
    """The number a line that holds *label* has on the last (or first) screen that shows it."""
    found = [ln.split(".")[0].strip() for ln in out.splitlines() if label in ln and ln.strip()[:1].isdigit()]
    assert found, f"no line with {label!r}"
    return found[-1 if last else 0]


def chosen(out: str) -> list:
    """The lines of *out* that can be chosen by a number."""
    return [ln for ln in out.splitlines() if re.match(r"\s+\d+\. ", ln)]


MAIN = {"network": "1", "github": "2", "folders": "3", "slurm": "4", "variables": "5", "boxhome": "6", "keyring": "7",
        "allowed": "8", "refused": "9"}
NET = {"all": "1", "none": "2", "limit": "3", "list": "4"}
HOSTS = {"claude": "1", "python": "2", "conda": "3", "literature": "4"}
SLURM = {"enabled": "1", "enabled_more": "2", "max_jobs": "3", "max_time": "5", "partitions": "9", "account": "10"}


def hosts(*answers: str):
    """Answers given on the list of hosts, then back to the end."""
    return menu(MAIN["network"], NET["list"], *answers, "0", "0", "0")


def allow() -> list:
    return cfg()["network"]["allow"]


def test_the_first_level_and_leaving_it(env: dict) -> None:
    out = menu("0")
    assert out.exit_code == 0, out.output
    for word in ("Network", "Folders", "Slurm jobs", "Show what a box started here is allowed", "Show what was refused",
                 "Variables", "0. Quit"):
        assert word in out.output
    for word in ("All settings", "by command"):
        assert word not in out.output
    for word in ("0. Quit",):
        assert word in out.output
    assert "same network as this machine" in out.output and "Slurm jobs   off" in out.output
    assert menu().exit_code == 0 and menu("").exit_code == 0            # no answers at all, and Enter alone
    assert "A number from 0 to 9" in menu("99", "x", "0").output
    assert "\x1b" not in out.output                                     # no colour and no cursor movement here


def test_rows_that_do_something_are_set_apart_and_say_what_they_do(env: dict) -> None:
    """State is a mark on a row; the other rows are instructions, after one empty line."""
    verbs = ("Show", "Check", "Add", "Install", "Update", "Change", "Reset", "Edit", "More")
    screens = ((), (MAIN["network"],), (MAIN["network"], NET["list"]), (MAIN["folders"],),
               (MAIN["slurm"], SLURM["max_jobs"]), (MAIN["slurm"], SLURM["enabled_more"]))
    seen = 0
    for answers in screens:
        last = re.split(r"\n-+\n", menu(*answers).output)[len(answers) + 1]   # the screen the answers lead to
        for line in chosen(last):
            words = line.split(". ", 1)[1].strip()
            if words[:1] in "([" or words in ("Quit", "Back"):
                continue                                                # a row of state, or the way out
            if not answers and words.split()[0] in ("Network", "GitHub", "Folders", "Slurm", "Variables", "Box", "Keyring"):
                continue                                                # the screens of the first level
            if words.startswith(S.SETTINGS["path.parents"].label + ": "):
                continue                                                # a setting with its value, which opens
            assert words.startswith(verbs), (answers, line)
            seen += 1
    assert seen >= 9
    out = menu(MAIN["network"]).output
    assert "[so now]" not in out and "choose to" not in out
    assert "(x) Same network as this machine" in out and "( ) No network" in out
    assert "( ) Only the hosts on the list" in out and "Edit the list" in out
    lines = hosts().output.splitlines()
    at = next(i for i, ln in enumerate(lines) if f"[ ] {list(PR.PRESETS)[-1]}" in ln)   # the last preset
    assert lines[at + 1] == "" and "Add another host" in lines[at + 2]  # one empty line, then what can be done


def test_the_network_screens_show_what_holds(env: dict) -> None:
    CliRunner().invoke(walls, ["setup", "--no-image", "--no-claude", "--network", "packages"])
    CliRunner().invoke(walls, ["net", "allow", "example.org", "--yes"])
    out = menu(MAIN["network"]).output
    assert "only the hosts on the list: claude, python, conda, 1 host(s) added by hand" in out
    assert "(x) Only the hosts on the list   (claude, python, conda, 1 host(s) added by hand)" in out
    assert "( ) Same network as this machine" in out
    out = hosts().output
    for line in ("[x] claude", "[x] python", "[x] conda", "[x] example.org   added by hand"):
        assert line in out, line
    assert "github" not in out                                           # offered on a screen of its own
    assert "Not in force now" not in out
    # choosing what holds already opens the list it leads to; the other two say so
    assert "Hosts on the list" in menu(MAIN["network"], NET["limit"]).output
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "none", "--global"])
    assert "It is so already." in menu(MAIN["network"], NET["none"]).output
    assert "Not in force now" in hosts().output


def test_allowing_anything_takes_the_word_and_is_shown_first(env: dict) -> None:
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    for name in ("python", "literature"):
        for answer in ("", "y", "no"):
            out = hosts(HOSTS[name], answer)
            assert "This weakens the wall: boxes can reach the new hosts, and send data there." in out.output
            assert allow() == [], (name, answer)
    out = hosts(HOSTS["python"], "yes")
    shown, question = out.output.index("For boxes started in this folder"), out.output.index("Type yes and Enter to change it, or just Enter to cancel")
    assert shown < question and out.output.index("): files.pythonhosted.org:443, pypi.org:443") < question
    assert out.output.index(PR.PRESETS["python"].danger) < question
    assert "Added files.pythonhosted.org, pypi.org to network.allow; written to" in out.output and "$ walls" not in out.output and set(allow()) == set(PR.PRESETS["python"].entries)
    assert "[x] python" in out.output
    # taking the tick away gives nothing away: no question
    out = hosts(HOSTS["python"])
    assert "Removed files.pythonhosted.org, pypi.org from network.allow; written to" in out.output and allow() == [] and "Type yes" not in out.output
    # a part of a preset is shown as a part, and choosing it allows the rest
    CliRunner().invoke(walls, ["config", "add", "network.allow", "pypi.org:443", "--global"])
    assert "only the hosts on the list: part of python" in menu("0").output
    out = hosts(HOSTS["python"], "yes")
    assert "[-] python Python packages (PyPI) 1 of its 2 hosts allowed; this row allows the rest" in " ".join(
        out.output.split())
    assert "): files.pythonhosted.org:443\n" in out.output
    assert set(allow()) == set(PR.PRESETS["python"].entries)


def test_a_preset_allowed_in_part_names_its_hosts_each_with_a_box(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the rest of a preset is can be read before it is allowed, and one host of it can be taken alone."""
    CliRunner().invoke(walls, ["config", "add", "network.allow", "claude.ai:443"])
    monkeypatch.setattr(R, "read_log", lambda: [{"target": "api.anthropic.com:443", "reason": R.NOT_LISTED,
                                                 "folder": C.folder_key(env["proj"])}])
    out = hosts().output
    at = out.index("[-] claude")
    lines = out[at:].splitlines()[:6]
    assert "1 of its 5 hosts allowed" in lines[0]
    assert [ln.split(". ", 1)[1].rstrip() for ln in lines[1:]] == [
        "    [ ] api.anthropic.com   a box asked for it", "    [x] claude.ai",
        "    [ ] code.claude.com", "    [ ] downloads.claude.ai", "    [ ] platform.claude.com"]
    assert "[ ] python" in out and "files.pythonhosted.org" not in out      # a whole or empty preset is one row
    # one host of it alone, with the word
    out = hosts(number(out, "downloads.claude.ai"), "yes")
    assert "Added downloads.claude.ai to network.allow; written to" in out.output
    assert allow() == ["claude.ai:443", "downloads.claude.ai:443"]
    assert "2 of its 5 hosts allowed" in out.output
    # and one taken off again, without a question
    out = hosts(number(hosts().output, "[x] claude.ai"))
    assert "Removed claude.ai from network.allow; written to" in out.output and allow() == ["downloads.claude.ai:443"]


def test_a_host_is_typed_checked_and_takes_the_word(env: dict) -> None:
    add = number(hosts().output, "Add another host")
    for typed, why in (("127.0.0.1:8888", "an address, not a name"), ("pyton", "did you mean python?"),
                       ("--yes", "neither a preset nor a host name"), ("-y", "neither a preset nor a host name")):
        out = hosts(add, typed, "yes")
        assert why in out.output and allow() == [] and "Type yes" not in out.output, typed
    out = hosts(add, "example.org", "y")
    assert "walls does not know example.org" in out.output and "has no effect yet" in out.output and allow() == []
    out = hosts(add, "example.org", "yes")
    assert allow() == ["example.org:443"] and "[x] example.org   added by hand" in out.output
    # the tick taken away removes it; it stays in sight, and putting it back takes the word again
    row = number(out.output, "[x] example.org")
    out = hosts(row, row, "")
    assert "Removed example.org from network.allow; written to" in out.output and "[ ] example.org   removed just now" in out.output
    assert "Type yes and Enter to change it, or just Enter to cancel" in out.output and allow() == []
    assert "example.org" not in hosts().output


def test_hosts_a_box_asked_for_are_rows_to_tick_and_take_the_word(env: dict) -> None:
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    assert "a box asked for it" not in hosts().output and menu_module.ASKED_HEADING not in hosts().output
    log = R.log_path()
    log.parent.mkdir(parents=True)
    rows = ["pypi.org:443", "api.anthropic.com.evil.example:443", "\x1b]0;title\x07.example:443", "127.0.0.1:8888",
            "data.example.org:8080", "login1:443", "zenodo.org:443", "zenodo.org:443"]
    here = C.folder_key(env["proj"])
    log.write_text("".join(json.dumps({"time": "t", "folder": here, "target": t, "status": 403,
                                       "reason": R.NOT_LISTED}) + "\n" for t in rows)
                   + json.dumps({"time": "t", "folder": here, "target": "other.example:443", "status": 502,
                                 "reason": "could not connect"}) + "\n"
                   + json.dumps({"time": "t", "folder": "/another/folder", "target": "elsewhere.example:443",
                                 "status": 403, "reason": R.NOT_LISTED}) + "\n")
    out = hosts().output
    assert "elsewhere.example" not in out                               # what a box of another folder asked for
    assert "\x1b" not in out and "\x07" not in out
    # a list of its own, under a heading and below the others; the rows are the names alone
    assert re.search(r"\n\n +" + re.escape(menu_module.ASKED_HEADING) + r"\n", out)       # an empty line above it
    main, _, below = out.partition(menu_module.ASKED_HEADING + "\n")
    asked = chosen(below.split("\n\n")[0])
    assert [ln.split("] ")[1] for ln in asked] == ["api.anthropic.com.evil.example", "zenodo.org"]
    assert all("[ ]" in ln for ln in asked) and "not known to walls" not in out
    assert "pathways" in main and "zenodo.org" not in main and "Add another host" in below
    # only what 'walls net allow' takes, and only what was refused for not being on the list
    for never in ("127.0.0.1", "8080", "login1", "other.example"):
        assert never not in out, never
    assert "[ ] python Python packages (PyPI) a box asked for it" in " ".join(out.split())
    assert "Claude can be misled by text it reads" in out and "check that you know the site" in out
    row = number(out, "zenodo.org")
    out = hosts(row, "")
    assert "$ walls" not in out.output and "walls does not know zenodo.org." in out.output
    assert out.output.index("): zenodo.org:443") < out.output.index("Type yes and Enter to change it, or just Enter to cancel")
    assert allow() == []
    out = hosts(row, "yes")
    assert allow() == ["zenodo.org:443"] and "[x] zenodo.org   added by hand" in out.output
    after = hosts().output                                              # allowed: in the list above, no longer below
    assert after.index("[x] zenodo.org   added by hand") < after.index(menu_module.ASKED_HEADING)
    assert "zenodo.org" not in after.split(menu_module.ASKED_HEADING)[1]
    assert "Added zenodo.org to network.allow; written to" in out.output
    # many names do not push the rest off the screen
    log.write_text("".join(json.dumps({"time": "t", "folder": here, "target": f"h{i:03}.example:443", "status": 403,
                                       "reason": R.NOT_LISTED}) + "\n" for i in range(40)))
    out = hosts().output
    assert len(re.findall(r"\[ \] h\d\d\d\.example\n", out)) == 15 and "25 more hosts were asked for" in out
    # the first screen's action shows the same as the command, and says where to tick
    out = menu(MAIN["refused"], "0").output
    assert "Hosts that boxes of this folder asked for:" in out and "the list of hosts" in " ".join(out.split()) and "Slurm requests of boxes that were refused:" in out and "$ walls" not in out


def test_the_network_itself(env: dict) -> None:
    out = menu(MAIN["network"], NET["limit"], "0", "0")                   # narrower: no question
    assert "New value apptainer.network = relay written to" in out.output and "Type yes" not in out.output
    assert cfg()["apptainer"]["network"] == "relay" and "nothing yet: Claude needs the preset claude" in out.output
    assert "config.toml. Counts for boxes started from now on." in out.output
    assert "(x) Only the hosts on the list" in out.output
    for answer in ("", "y", "ye", "no"):
        out = menu(MAIN["network"], NET["all"], answer, "0", "0")
        assert "This weakens the wall: boxes reach everything this machine reaches" in out.output
        assert "Nothing was changed." in out.output and cfg()["apptainer"]["network"] == "relay", answer
    out = menu(MAIN["network"], NET["all"], "yes", "0", "0")
    assert cfg()["apptainer"]["network"] == "host" and "(x) Same network as this machine" in out.output
    out = menu(MAIN["network"], NET["none"], "0", "0")
    assert cfg()["apptainer"]["network"] == "none" and "Type yes" not in out.output
    out = menu(MAIN["network"], NET["limit"], "", "0", "0")               # from none to the list is wider
    assert "boxes reach the hosts on the list" in out.output and cfg()["apptainer"]["network"] == "none"


def test_slurm_on_and_a_limit(env: dict) -> None:
    first = menu(MAIN["slurm"]).output
    assert number(first, "Longest time of a job") == SLURM["max_time"] and "[ ] Slurm jobs from a box" in first
    out = menu(MAIN["slurm"], SLURM["enabled"], "yes", "0", "0")          # tick it
    assert "boxes can submit jobs in your name" in out.output and cfg()["slurm"]["enabled"] is True
    assert "New value slurm.enabled = on written to" in out.output
    assert "[x] Slurm jobs from a box" in out.output and "Slurm jobs   on" in out.output
    out = menu(MAIN["slurm"], SLURM["enabled_more"], "0", "0", "0")       # the same as one of two
    assert "(x) On" in out.output and "( ) Off" in out.output
    out = menu(MAIN["slurm"], SLURM["max_jobs"], "1", "2", "0", "0", "0")           # fewer jobs at once: no question
    assert cfg()["slurm"]["max_jobs"] == 2 and "weakens" not in out.output
    out = menu(MAIN["slurm"], SLURM["max_jobs"], "1", "8", "", "0", "0", "0")       # more: Enter alone does not write
    assert "boxes can have more jobs at once" in out.output and cfg()["slurm"]["max_jobs"] == 2
    out = menu(MAIN["slurm"], SLURM["max_jobs"], "1", "2", "0", "0", "0")
    assert "It is so already." in out.output
    out = menu(MAIN["slurm"], SLURM["max_time"], "1", "not a time", "0", "0", "0")  # checked before any question
    assert cfg()["slurm"]["max_time"] == "00:15:00" and "is not a time limit walls accepts" in out.output
    assert "weakens" not in out.output and "Type yes" not in out.output
    out = menu(MAIN["slurm"], SLURM["partitions"], "1", "bad name!", "", "0", "0", "0")
    assert "not a valid partition name" in out.output and "Type yes" not in out.output
    # a setting without a rule says so, in a sentence that reads
    out = menu(MAIN["slurm"], SLURM["account"], "1", "abc", "yes", "0", "0", "0")
    assert "walls cannot tell whether this change weakens the wall." in out.output and cfg()["slurm"]["account"] == "abc"
    assert "This weakens the wall: walls" not in out.output
    out = menu(MAIN["slurm"], SLURM["account"], "2", "yes", "0", "0", "0")          # back to what is built in
    assert "New value slurm.account = (empty) written to" in out.output and cfg()["slurm"]["account"] == ""
    out = menu(MAIN["slurm"], SLURM["enabled"], "0", "0")                 # the tick taken away: no question
    assert cfg()["slurm"]["enabled"] is False and "Type yes" not in out.output


def test_a_change_is_for_this_folder_and_held_against_what_holds_here(env: dict) -> None:
    """The menu changes the permissions of the current folder only, and never asks where a change counts."""
    here = os.path.realpath(str(env["proj"]))
    jobs = (MAIN["slurm"], SLURM["max_jobs"])
    CliRunner().invoke(walls, ["config", "set", "slurm.max_jobs", "5", "--global"])
    out = menu(*jobs, "1", "8", "", "0", "0", "0")                                       # 8 here, from 5: Enter
    assert "Where should it count?" not in out.output and "counts for all folders" not in out.output
    assert f"For boxes started in this folder ({here})." in out.output
    assert "boxes can have more jobs at once" in out.output and cfg()["slurm"]["max_jobs"] == 5
    out = menu(*jobs, "1", "8", "yes", "0", "0", "0")
    assert "New value slurm.max_jobs = 8 written to" in out.output and "--global" not in out.output
    assert cfg()["slurm"]["max_jobs"] == 8 and cfg(None)["slurm"]["max_jobs"] == 5
    assert "(in this folder; for all folders: 5)" in out.output
    out = menu(*jobs, "1", "6", "0", "0", "0")                                           # from 8: narrower
    assert "Type yes" not in out.output and cfg()["slurm"]["max_jobs"] == 6
    # back to the value for all folders
    out = menu(*jobs, "2", "0", "0", "0")
    assert "New value slurm.max_jobs = 5 written to" in out.output and cfg()["slurm"]["max_jobs"] == 5
    assert "Reset to the value" not in menu(*jobs, "0", "0", "0").output     # nothing of the folder's to reset
    # the network is a permission of the folder too
    out = menu(MAIN["network"], NET["limit"], "0", "0")
    assert cfg()["apptainer"]["network"] == "relay" and cfg(None)["apptainer"]["network"] == "host"
    # the limits for all folders together are said, not rows
    inside = menu(MAIN["slurm"]).output
    assert S.SETTINGS["slurm.user_max_jobs"].label not in inside
    assert "The boxes of all your folders together: at most 5 jobs at once" in inside


def test_the_folder_is_recorded_as_walled_and_a_folder_no_box_starts_in_is_refused(env: dict) -> None:
    here = os.path.realpath(str(env["proj"]))
    assert menu("0").exit_code == 0 and menu(MAIN["slurm"], "0", "0").exit_code == 0
    assert not W.entries()                                              # looking records nothing
    menu(MAIN["slurm"], SLURM["enabled"], "", "0", "0")                 # asked, and not answered yes
    assert not W.entries()
    menu(MAIN["network"], NET["limit"], "0", "0")                       # the first change
    assert [(e.path, e.kind) for e in W.entries()] == [(here, "folder")]
    os.chdir(env["home"])
    out = menu("0")
    assert out.exit_code != 0 and "walls starts no box in this folder" in out.output and "home folder" in out.output
    assert len(W.entries()) == 1


def test_folders_are_checked_shown_in_full_and_removed_for_this_folder_only(env: dict, tmp_path: Path) -> None:
    data = tmp_path / "shared" / "data"
    data.mkdir()
    write = number(menu(MAIN["folders"]).output, "Add a folder a box can write")
    out = menu(MAIN["folders"], write, str(tmp_path / "shared" / "nothing"), "yes", "0", "0")
    assert "is not a folder that exists" in out.output and "Type yes" not in out.output
    out = menu(MAIN["folders"], write, str(data), "", "0", "0")
    question = out.output.index("Type yes and Enter to change it, or just Enter to cancel")
    assert out.output.index(f"The folder: {data}, to read and write.") < question
    assert out.output.index("For boxes started in this folder") < question and cfg()["mounts"]["rw"] == []
    out = menu(MAIN["folders"], write, str(data), "yes", "0", "0")
    assert cfg()["mounts"]["rw"] == [str(data)] and cfg(None)["mounts"]["rw"] == [], out.output
    assert f"[x] {data}   read and write" in out.output
    # what is set for all folders is shown and not changed here: its row says the command
    other = tmp_path / "shared" / "other"
    other.mkdir()
    CliRunner().invoke(walls, ["config", "add", "mounts.rw", str(other), "--global"])
    out = menu(MAIN["folders"], "0", "0")
    line = next(ln for ln in out.output.splitlines() if f"[x] {other}   read and write; set for all folders" in ln)
    assert line not in chosen(out.output)                               # in sight, and not to choose
    assert "this menu changes the permissions of this folder only" in out.output and "--global" not in out.output
    assert sorted(cfg()["mounts"]["rw"]) == sorted([str(data), str(other)])
    # the folder's own: the tick taken away removes it, without a question
    out = menu(MAIN["folders"], number(out.output, f"{data}   read and write"), "0", "0")
    assert f"Removed {data} from mounts.rw; written to" in out.output
    assert cfg()["mounts"]["rw"] == [str(other)] and "Type yes" not in out.output
    assert f"[ ] {data}   read and write; removed just now" in out.output        # in sight, to put back


def test_built_in_entries_stay_and_a_folder_s_list_of_partitions_is_whole(env: dict) -> None:
    out = menu(MAIN["variables"], "0", "0")
    line = next(ln for ln in out.output.splitlines() if "[x] TERM   built in" in ln)
    assert line not in chosen(out.output) and "Variables\n---------\n" in out.output
    CliRunner().invoke(walls, ["config", "set", "slurm.partitions", "short", "normal", "--global"])
    inside = menu(MAIN["slurm"], SLURM["partitions"])
    assert "[x] short   set for all folders" in inside.output
    assert "A folder's own list stands in place of the one for all folders" in inside.output
    out = menu(MAIN["slurm"], SLURM["partitions"], number(inside.output, "Add an entry"), "gpu", "yes",
               "0", "0", "0")
    assert "Added gpu to slurm.partitions; written to" in out.output
    assert cfg(str(env["proj"]))["slurm"]["partitions"] == ["short", "normal", "gpu"]


def test_a_variable_of_the_shell_is_handed_to_a_box_after_the_word(env: dict) -> None:
    add = number(menu(MAIN["variables"]).output, "Add a variable")
    out = menu(MAIN["variables"], add, "GITHUB_TOKEN", "", "0", "0")
    assert "The name looks like a login or a token." in out.output and "boxes can read the new variables" in out.output
    assert "GITHUB_TOKEN" not in cfg()["shell"]["env_pass"]
    out = menu(MAIN["variables"], add, "LANG", "yes", "0", "0")
    assert "looks like a login" not in out.output and "Added LANG to shell.env_pass; written to" in out.output
    assert "LANG" in cfg()["shell"]["env_pass"] and "LANG" not in cfg(None)["shell"]["env_pass"]
    out = menu(MAIN["variables"], number(out.output, "[x] LANG"), "0", "0")
    assert "LANG" not in cfg()["shell"]["env_pass"] and "[ ] LANG   removed just now" in out.output


def test_the_menu_holds_the_settings_of_permissions_and_no_command_to_type(env: dict) -> None:
    """What a box may read, write, reach and submit is in the menu; nothing in it is a command to type."""
    screens = {"main": menu("0").output, "network": menu(MAIN["network"]).output, "hosts": hosts().output,
               "folders": menu(MAIN["folders"]).output, "slurm": menu(MAIN["slurm"]).output,
               "variables": menu(MAIN["variables"]).output, "github": menu(MAIN["github"]).output}
    everything = "\n".join(screens.values())
    assert "by command" not in everything and "walls config set" not in everything and "--global" not in everything
    for key, s in S.SETTINGS.items():
        if not s.menu:
            assert s.label not in everything, key
    in_menu = [k for k, s in S.SETTINGS.items() if s.menu]
    assert in_menu == ["apptainer.network", "network.allow", "github.read", "github.repos", "github.public", "mounts.ro", "mounts.rw", "path.mount_host_path",
                       "path.parents", "slurm.enabled", "slurm.max_jobs", "slurm.max_submissions_per_day", "slurm.max_time",
                       "slurm.max_cpus", "slurm.max_mem", "slurm.max_array", "slurm.partitions", "slurm.account",
                       "slurm.allow_shared_pid", "shell.env_pass", "paths.own_home", "launch.allow_shared_keyring"]
    for key in in_menu:
        if S.SETTINGS[key].group == "slurm":
            assert S.SETTINGS[key].label in screens["slurm"], key
            n = number(screens["slurm"], S.SETTINGS[key].label)
            out = menu(MAIN["slurm"], n, "0", "0", "0")
            assert out.exit_code == 0, key
    assert S.SETTINGS["path.mount_host_path"].label in screens["folders"]
    assert not C.load_raw().get("slurm")


def test_values_with_escape_sequences_and_odd_answers_are_harmless(env: dict) -> None:
    raw = C.load_raw()
    raw.setdefault("shell", {})["env_pass"] = ["A\x1b[2J\x07evil"]
    try:
        C.save_raw(raw)
    except C.ConfigError:
        pass                                                         # refused where it is written: nothing to show
    out = menu(MAIN["variables"], "0", "0")
    assert "\x1b" not in out.output and "\x07" not in out.output
    assert menu("²", "0").exit_code == 0                             # a digit that is no number
    # a value that starts with a dash is a value
    out = menu(MAIN["slurm"], SLURM["account"], "1", "-x", "yes", "0", "0", "0")
    assert cfg()["slurm"]["account"] == "-x", out.output


def test_in_a_box_the_menu_says_where_to_run_it(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WALLS_BOX", "1")
    out = menu("1", "2")
    assert out.exit_code != 0 and "outside the box" in out.output and "Network" not in out.output


def test_the_other_screens_run_their_commands(env: dict) -> None:
    first = menu("0").output                               # installing Claude Code and the check are commands
    assert "Claude Code" not in first and "doctor" not in first and "Check the installation" not in first
    out = menu(MAIN["allowed"], "0")
    assert "walls run --dry-run" not in out.output
    assert "# command:" not in out.output and "export PATH" not in out.output
    out = hosts(number(hosts().output, "Show the list in full"))
    assert "$ walls" not in out.output and "Boxes reach:" in out.output
    for cut in range(1, 9):                                               # the answers end anywhere: it ends
        assert menu(*["1", "4", HOSTS["python"], "yes", "0", "3", "1", "9", "x"][:cut]).exit_code == 0
    assert CliRunner().invoke(walls, ["permissions", "--numbers"], input="0\n").exit_code == 0
    assert CliRunner().invoke(walls, ["menu"], input="0\n").exit_code == 2  # the name of 0.4.8 is gone
    assert "permissions" in CliRunner().invoke(walls, ["--help"]).output


def test_the_question_before_a_host_is_allowed_says_what_it_risks(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the arrow keys: a text of its own per preset, a general one for other hosts, and yes or no to choose."""
    from walls import menu as M

    seen: list = []

    def choose(title, text, rows, back="Back", inline=False, popup=None):
        seen.append((title, " ".join(text), [r.label for r in rows], popup))
        return rows[1].act()                                 # No

    monkeypatch.setattr(M._Mode, "arrows", True)
    monkeypatch.setattr(M, "choose", choose)
    for name in PR.PRESETS:
        M._allow([name])
        title, text, labels, popup = seen[-1]
        assert PR.PRESETS[name].danger in text and popup == 1
        assert "It counts for boxes started in this folder" in text and "has no effect yet" in text
        if len(PR.PRESETS[name].entries) == 1:
            assert title == f"Allow '{name}' ({PR.PRESETS[name].entries[0][:-4]})?"
            continue
        assert title == f"Allow the hosts of '{name}'?"
        many = f"these {len(PR.PRESETS[name].entries)} hosts"
        assert labels == [f"Yes, I know {many} and that having Claude connect to them is in my best interest.",
                          "No, do not allow them"]
    assert len({PR.PRESETS[name].danger for name in PR.PRESETS}) == len(PR.PRESETS)
    # one host of a preset: the preset's text
    M._allow(["pypi.org"])
    title, text, labels, _ = seen[-1]
    assert title == "Allow pypi.org?" and "pypi.org is one of the hosts of 'python'" in text
    assert PR.PRESETS["python"].danger in text and "It allows:" not in text
    assert labels == ["Yes, I know pypi.org and that having Claude connect to it is in my best interest.",
                      "No, do not allow pypi.org"]
    # a host walls does not know: the general text, with its name
    M._allow(["zenodo.org"])
    title, text, labels, _ = seen[-1]
    assert title == "Allow zenodo.org?" and "walls does not know zenodo.org." in text
    assert "anything Claude can read in a box could be sent there" in text
    assert labels[1] == "No, do not allow zenodo.org"
    assert allow() == []                                     # No each time: nothing written
    monkeypatch.setattr(M, "choose", lambda *a, **k: a[2][0].act())      # Yes
    M._allow(["zenodo.org"])
    assert allow() == ["zenodo.org:443"]


def test_hosts_for_all_folders_are_shown_and_not_changed_in_the_menu(env: dict) -> None:
    CliRunner().invoke(walls, ["setup", "--no-image", "--no-claude", "--network", "own"])        # for all folders
    CliRunner().invoke(walls, ["net", "allow", "example.org", "--yes", "--global"])
    out = hosts().output
    fixed = [ln for ln in out.splitlines() if "set for all folders" in ln and "[x]" in ln]
    assert any("[x] claude Claude Code itself set for all folders" in " ".join(ln.split()) for ln in fixed)
    assert any("[x] example.org   added by hand; set for all folders" in ln for ln in fixed)
    assert not set(fixed) & set(chosen(out)) and "--global" not in out      # in sight, not to choose, no command
    assert "this menu changes the permissions of this folder only" in out
    before = cfg(None)["network"]["allow"]
    # what the folder adds is its own, and comes off again here
    python = number(out, "] python ")
    out = hosts(python, "yes")
    assert set(allow()) - set(before) == set(PR.PRESETS["python"].entries) and cfg(None)["network"]["allow"] == before
    out = hosts(python)
    assert " from network.allow; written to" in out.output and allow() == before




def test_text_is_folded_between_words_at_80_when_the_width_is_not_known(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    from walls import menu as M

    monkeypatch.setattr(M, "WRAP_MAX", 100)
    monkeypatch.delenv("COLUMNS")
    assert M._width() == 80                                             # no terminal to ask
    monkeypatch.setenv("COLUMNS", "60")
    assert M._width() == 59
    monkeypatch.setenv("COLUMNS", "300")
    assert M._width() == 100                                            # not wider than reads well
    monkeypatch.delenv("COLUMNS")
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    out = hosts(HOSTS["literature"], "").output
    lines = out.splitlines()
    assert max(len(ln) for ln in lines if "$ walls" not in ln and str(env["proj"]) not in ln) <= 80
    # a paragraph goes on at the margin of its first line, a row under its own words
    at = next(i for i, ln in enumerate(lines) if ln.startswith("  literature: These hosts belong"))
    assert lines[at + 1].startswith("  ") and not lines[at + 1].startswith("   ") and lines[at][-1].isalpha() | (lines[at][-1] in ",(")
    assert "".join(ln.strip() + " " for ln in lines[at:at + 6]).startswith("literature: " + PR.PRESETS["literature"].danger[:150])
    row = next(i for i, ln in enumerate(lines) if "[ ] conda" in ln)
    assert len(lines[row]) <= 80
    monkeypatch.setenv("COLUMNS", "50")
    lines = hosts().output.splitlines()
    row = next(i for i, ln in enumerate(lines) if "[ ] conda" in ln)
    assert max(len(ln) for ln in lines) <= 49 and lines[row + 1].startswith(" " * 10) and "Anaconda" in lines[row + 1]


def test_a_typed_value_that_is_refused_is_asked_for_again(env: dict, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    write = number(menu(MAIN["folders"]).output, "Add a folder a box can write")
    out = menu(MAIN["folders"], write, str(tmp_path / "nothing"), str(data), "yes", "0", "0")
    assert out.output.count("(Enter: cancel)") == 2
    assert "is not a folder that exists" in out.output and cfg()["mounts"]["rw"] == [str(data)]
    # Enter alone ends the asking, and nothing is changed
    out = menu(MAIN["folders"], write, str(tmp_path / "nothing"), "", "0", "0")
    assert out.output.count("(Enter: cancel)") == 2 and cfg()["mounts"]["rw"] == [str(data)]
    # a number of jobs, and a host
    CliRunner().invoke(walls, ["config", "set", "slurm.enabled", "true"])
    out = menu(MAIN["slurm"], SLURM["max_jobs"], "1", "many", "-3", "7", "yes", "0", "0", "0")
    assert out.output.count("New value for slurm.max_jobs (Enter: cancel)") == 3 and cfg()["slurm"]["max_jobs"] == 7
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay"])
    add = number(hosts().output, "Add another host")
    out = hosts(add, "not a host", "zenodo.org", "yes")
    assert out.output.count("Host to allow for boxes started here") == 2 and "zenodo.org:443" in allow()


def test_with_numbers_a_row_that_cannot_be_chosen_says_why(env: dict, tmp_path: Path) -> None:
    shared = tmp_path / "for-all"
    shared.mkdir()
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    CliRunner().invoke(walls, ["net", "allow", "zenodo.org", "--global", "--yes"])
    CliRunner().invoke(walls, ["config", "add", "mounts.ro", str(shared), "--global"])
    for out in (hosts().output, menu(MAIN["folders"], "0").output):
        rows = [ln for ln in out.splitlines() if ln.startswith("      [") or ln.startswith("      (")]
        assert rows and all("set for all folders" in ln or "built in" in ln for ln in rows), rows


def test_the_settings_that_became_a_folders_own_are_in_the_menu_except_the_one_for_developing_walls(
        env: dict, tmp_path: Path) -> None:
    assert not S.SETTINGS["install.allow_writable"].menu
    first = menu().output
    assert "Keyring      a box never shares yours" in first
    everything = first + menu(MAIN["folders"], "0").output + menu(MAIN["slurm"], "0").output
    assert S.SETTINGS["install.allow_writable"].label not in everything
    # the keyring: asked first, for this folder only
    out = menu(MAIN["keyring"], "1", "yes", "0", "0")
    assert "New value launch.allow_shared_keyring = on written to" in out.output and "Type yes" in out.output
    assert cfg()["launch"]["allow_shared_keyring"] is True and cfg(None)["launch"]["allow_shared_keyring"] is False
    assert "Keyring      a box may share the session keyring of your shell" in menu().output
    # a whole folder around PATH folders: one that exists, for this folder only; the built-in one cannot be chosen
    tools = tmp_path / "tools"
    tools.mkdir()
    folders = menu(MAIN["folders"]).output
    row = number(folders, S.SETTINGS["path.parents"].label)
    inside = menu(MAIN["folders"], row).output
    assert "      [x] ~/.pixi   built in" in inside
    add = number(inside.split("Whole folders around PATH folders\n", 1)[1], "Add an entry")
    out = menu(MAIN["folders"], row, add, str(tmp_path / "nothing"), str(tools), "yes", "0", "0", "0")
    assert "is not a folder that exists" in out.output and f"Added {tools} to path.parents; written to" in out.output
    assert cfg()["path"]["parents"] == ["~/.pixi", str(tools)] and cfg(None)["path"]["parents"] == ["~/.pixi"]
    # Slurm in a box that shares the machine's processes: a row of the Slurm screen
    assert S.SETTINGS["slurm.allow_shared_pid"].label in menu(MAIN["slurm"], "0").output


def test_the_box_home_of_a_folder_is_a_row_of_the_first_screen(env: dict) -> None:
    assert "Box home     this folder's own" in menu().output
    out = menu(MAIN["boxhome"], "2", "", "0", "0")                            # off: it weakens, and is asked
    assert "Type yes" in out.output and "share their home folder with the boxes of other folders" in out.output
    assert cfg()["paths"]["own_home"] is True
    out = menu(MAIN["boxhome"], "2", "yes", "0", "0")
    assert "New value paths.own_home = off written to" in out.output
    assert cfg()["paths"]["own_home"] is False and cfg(None)["paths"]["own_home"] is True
    assert cfg()["paths"]["home"] == str(C.walls_home() / "home")
    assert "Box home     shared with the boxes of your other folders" in menu().output
    out = menu(MAIN["boxhome"], "1", "0", "0")                                # on again: not asked
    assert "Type yes" not in out.output and cfg()["paths"]["own_home"] is True
    assert cfg()["paths"]["home"] == str(C.own_home_path(Path.cwd()))


def test_what_a_box_is_told_is_laid_out_for_the_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    from walls import info as I
    from walls import menu as M

    text = I.render(I.Facts(folder="/p", folder_in_box="/p", network="relay", allow=['a.example:443', 'x  y"z'],
                            presets=[("python", "Python packages")], image="i.sif", version="1"))
    monkeypatch.setattr(M._Mode, "arrows", True)
    monkeypatch.setattr(M._Mode, "background", "dark")
    monkeypatch.setattr(M, "_bullet", lambda: "\u2022 ")
    for width in (99, 50):
        monkeypatch.setattr(M, "_width", lambda: width)
        plain = M._told(text)
        assert all(ln.startswith("  ") or not ln for ln in plain) and "\x1b" not in "".join(plain)
        assert all(len(ln) <= width for ln in plain if "walls config" not in ln), width
        assert " ".join(" ".join(plain).replace("\u2022 ", "- ").split()) == " ".join(text.split())     # nothing is lost
    monkeypatch.setattr(M._Mode, "styled", True)
    painted = M._told(text)
    assert "  \x1b[1;96mNETWORK\x1b[0m" in painted
    assert '      \x1b[36m"/p"\x1b[0m\x1b[2m  (the walled folder)\x1b[0m' in painted
    assert '      \x1b[36m"x  y\\"z"\x1b[0m' in painted                                   # two spaces in a name do not end it
    assert '      \x1b[2mimage:\x1b[0m\x1b[36m  "i.sif"\x1b[0m' in painted
    assert any("\x1b[36m'walls net log --summary'\x1b[0m" in ln for ln in painted)
    assert M._items(["one", "two"]) == ["\u2022 one", "\u2022 two"] and M._items(["one"]) == ["one"]


def test_what_was_refused_is_laid_out_by_what_walls_knows(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    from walls import broker as B
    from walls import menu as M

    monkeypatch.setattr(M._Mode, "arrows", True)
    monkeypatch.setattr(M, "_bullet", lambda: "\u2022 ")
    monkeypatch.setattr(M, "_width", lambda: 99)
    assert M._refused_hosts() == ["  None."] and M._refused_requests() == ["  None."]
    here = C.folder_key(os.getcwd())
    rows = [("pypi.org:443", here), ("zenodo.org:443", here), ("cafe.github.com:443", here), ("evil.example:443", here),
            ("files.pythonhosted.org:443", here), ("elsewhere.example:443", "/another")]
    log = R.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps({"time": "t", "folder": f, "target": t, "status": 403, "reason": R.NOT_LISTED}) + "\n"
                           for t, f in rows))
    text = "\n".join(M._refused_hosts())
    assert text.startswith("  \u2022 Claude can be misled") and "elsewhere.example" not in text and "walls net allow" not in text
    assert ("\n\n  In the preset 'python' (Python packages (PyPI))\n      files.pythonhosted.org\n      pypi.org\n\n"
            "  Not known to walls: anything Claude can read could be sent there\n      evil.example\n      zenodo.org\n\n"
            "  gh's usage reports: not needed, nothing to do\n      cafe.github.com") in text
    root = B.ledger_root()
    root.mkdir(parents=True, exist_ok=True)
    asked = [{"time": f"2026-12-27T10:00:{n:02}", "cmd": "sbatch", "args": [f"--n{n}", "a\x1b[2J b"], "exit": 77,
              "message": "walls: refused (never): no\n"} for n in range(40)]
    (root / "broker.log").write_text("".join(json.dumps(e) + "\n" for e in [*asked, {"cmd": "squeue", "args": [], "exit": 0}]))
    lines = M._refused_requests()
    assert "the latest 30 of 40" in lines[0]
    assert lines[1:5] == ["", "  2026-12-27 10:00:39", "  sbatch --n39 'a?[2J b'", "      walls: refused (never): no"]
    assert sum(ln.startswith("  sbatch") for ln in lines) == 30
    monkeypatch.setattr(M._Mode, "styled", True)
    monkeypatch.setattr(M._Mode, "background", "dark")
    assert "      \x1b[36mevil.example\x1b[0m" in M._refused_hosts()
    assert "  \x1b[36msbatch --n39 'a?[2J b'\x1b[0m" in M._refused_requests()
