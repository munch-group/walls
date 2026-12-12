"""walls menu: every screen with typed answers (numbered prompts)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import presets as PR
from walls import relay as R
from walls import settings as S
from walls import walled as W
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
    return {"home": home, "proj": proj}


def menu(*answers: str):
    """Run the menu with one answer per question; it ends when the answers do."""
    return CliRunner().invoke(walls, ["menu"], input="".join(a + "\n" for a in answers))


def cfg(folder=None) -> dict:
    return C.effective(C.load_raw(), folder)


def number(out: str, label: str, last: bool = True) -> str:
    """The number a line that holds *label* has on the last (or first) screen that shows it."""
    found = [ln.split(".")[0].strip() for ln in out.splitlines() if label in ln and ln.strip()[:1].isdigit()]
    assert found, f"no line with {label!r}"
    return found[-1 if last else 0]


def test_the_first_level_and_leaving_it(env: dict) -> None:
    out = menu("0")
    assert out.exit_code == 0, out.output
    for word in ("Network", "Folders", "Slurm jobs", "What a box started here is allowed now", "What was refused",
                 "walls doctor", "Claude Code", "All settings", "0. Quit"):
        assert word in out.output
    assert "not limited" in out.output and "Slurm jobs   off" in out.output
    assert menu().exit_code == 0 and menu("").exit_code == 0            # no answers at all, and Enter alone
    assert "A number from 0 to 8" in menu("99", "x", "0").output


NET = {"limit": "1", "claude": "2", "python": "3", "conda": "4", "github": "5", "host": "6", "remove": "7",
       "show": "8", "none": "9", "all": "10"}


def allow() -> list:
    return cfg()["network"]["allow"]


def test_the_numbers_of_the_network_screen_do_not_move(env: dict) -> None:
    before = menu("1").output
    CliRunner().invoke(walls, ["setup", "--no-image", "--no-claude", "--network", "packages"])
    CliRunner().invoke(walls, ["net", "allow", "example.org", "--yes"])
    after = menu("1").output
    for label, n in (("Limit boxes", "1"), ("python: Python", "3"), ("github: GitHub", "5"), ("Allow another host", "6"),
                     ("Remove a host", "7"), ("Show the list", "8"), ("No network at all", "9"), ("No limits", "10")):
        assert number(before, label) == n == number(after, label), label
    assert "[so now]" in after and "[on the list: choose to remove]" in after
    assert "limited to: claude, python, conda, 1 host(s) added by hand" in after
    # a number typed ahead of a change means what it meant: 3 is python before and after "limit"
    out = menu("1", NET["limit"], NET["limit"])
    assert "It is so already." in out.output


def test_allowing_anything_takes_the_word_and_is_shown_first(env: dict) -> None:
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    for name in ("python", "github"):
        for answer in ("", "y", "no"):
            out = menu("1", NET[name], answer, "0", "0")
            assert "This weakens the wall: every box can reach the new hosts, and send data there." in out.output
            assert allow() == [], (name, answer)
    out = menu("1", NET["python"], "yes", "0", "0")
    shown, question = out.output.index("$ walls net allow python"), out.output.index("Type yes to change it")
    assert shown < question and out.output.index("For boxes of all folders: files.pythonhosted.org:443, pypi.org:443") < question
    assert out.output.index(PR.PRESETS["python"].opens) < question
    assert "added to network.allow (global)" in out.output and set(allow()) == set(PR.PRESETS["python"].entries)
    assert "[on the list: choose to remove]" in out.output
    # removing gives nothing away: no question
    out = menu("1", NET["python"], "0", "0")
    assert "$ walls net remove python" in out.output and allow() == [] and "Type yes" not in out.output
    # a status line that tells the truth about a part of a preset
    CliRunner().invoke(walls, ["config", "add", "network.allow", "pypi.org:443", "--global"])
    assert "limited to: part of python" in menu("0").output


def test_a_host_is_typed_checked_and_takes_the_word(env: dict) -> None:
    for typed, why in (("127.0.0.1:8888", "an address, not a name"), ("pyton", "did you mean python?"),
                       ("--yes", "neither a preset nor a host name"), ("-y", "neither a preset nor a host name")):
        out = menu("1", NET["host"], typed, "yes", "0", "0")
        assert why in out.output and allow() == [] and "Type yes" not in out.output, typed
    out = menu("1", NET["host"], "example.org", "y", "0", "0")
    assert "not known to walls" in out.output and "has no effect yet" in out.output and allow() == []
    out = menu("1", NET["host"], "example.org", "yes", "0", "0")
    assert allow() == ["example.org:443"]
    out = menu("1", NET["remove"], "1", "0", "0")
    assert "example.org:443" in out.output and allow() == []
    assert "The list is empty." in menu("1", NET["remove"], "0", "0").output


def test_the_network_itself(env: dict) -> None:
    out = menu("1", NET["limit"], "0", "0")                               # narrower: no question
    assert "$ walls config set --global apptainer.network -- relay" in out.output and "Type yes" not in out.output
    assert cfg()["apptainer"]["network"] == "relay" and "nothing yet (Claude needs the preset claude)" in out.output
    assert "This applies to boxes started from now on." in out.output
    for answer in ("", "y", "ye", "no"):
        out = menu("1", NET["all"], answer, "0", "0")
        assert "This weakens the wall: boxes reach everything this machine reaches" in out.output
        assert "Nothing was changed." in out.output and cfg()["apptainer"]["network"] == "relay", answer
    out = menu("1", NET["all"], "yes", "0", "0")
    assert cfg()["apptainer"]["network"] == "host"
    out = menu("1", NET["none"], "0", "0")
    assert cfg()["apptainer"]["network"] == "none" and "Type yes" not in out.output
    out = menu("1", NET["limit"], "", "0", "0")                           # from none to the list is wider
    assert "boxes reach the hosts on the list" in out.output and cfg()["apptainer"]["network"] == "none"


SLURM = {"enabled": "1", "max_jobs": "2", "max_time": "6", "partitions": "10", "account": "11"}


def test_slurm_on_and_a_limit(env: dict) -> None:
    assert number(menu("3").output, "Longest time of a job") == SLURM["max_time"]
    out = menu("3", SLURM["enabled"], "1", "yes", "0", "0", "0")          # turn it on
    assert "boxes can submit jobs in your name" in out.output and cfg()["slurm"]["enabled"] is True
    assert "$ walls config set --global slurm.enabled -- true" in out.output and "Slurm jobs from a box: on" in out.output
    out = menu("3", SLURM["max_jobs"], "1", "2", "0", "0", "0")           # fewer jobs at once: no question
    assert cfg()["slurm"]["max_jobs"] == 2 and "weakens" not in out.output
    out = menu("3", SLURM["max_jobs"], "1", "8", "", "0", "0", "0")       # more: Enter alone does not write
    assert "boxes can have more jobs at once" in out.output and cfg()["slurm"]["max_jobs"] == 2
    out = menu("3", SLURM["max_time"], "1", "not a time", "0", "0", "0")  # checked before any question
    assert cfg()["slurm"]["max_time"] == "00:15:00" and "is not a time limit walls accepts" in out.output
    assert "weakens" not in out.output and "Type yes" not in out.output
    out = menu("3", SLURM["partitions"], "1", "bad name!", "yes", "0", "0", "0")
    assert "not a valid partition name" in out.output and "Type yes" not in out.output
    # a setting without a rule says so, in a sentence that reads
    out = menu("3", SLURM["account"], "1", "abc", "yes", "0", "0", "0")
    assert "walls cannot tell whether this change weakens the wall." in out.output and cfg()["slurm"]["account"] == "abc"
    assert "This weakens the wall: walls" not in out.output
    out = menu("3", SLURM["account"], "2", "yes", "0", "0", "0")          # back to what is built in
    assert "$ walls config unset --global slurm.account" in out.output and cfg()["slurm"]["account"] == ""


def test_a_change_is_held_against_the_value_where_it_is_written(env: dict) -> None:
    """A folder with a higher value of its own must not hide that a change for all folders weakens."""
    here = str(env["proj"])
    out = menu("3", SLURM["max_jobs"], "1", "2", "0", "0", "0")
    assert "Where should it count?" not in out.output and "counts for all folders" in out.output
    W.add(env["proj"], "folder")
    CliRunner().invoke(walls, ["config", "set", "slurm.max_jobs", "10"])                 # this folder: 10
    assert cfg(here)["slurm"]["max_jobs"] == 10 and cfg()["slurm"]["max_jobs"] == 2
    out = menu("3", SLURM["max_jobs"], "1", "8", "2", "", "0", "0", "0")                 # 8 for all folders: Enter
    assert "Where should it count?" in out.output and "For boxes of all folders." in out.output
    assert "boxes can have more jobs at once" in out.output and cfg()["slurm"]["max_jobs"] == 2
    assert "(in this folder; for all folders: 2)" in out.output
    out = menu("3", SLURM["max_jobs"], "1", "8", "1", "0", "0", "0")                     # 8 here, from 10: narrower
    assert "For boxes of this folder only" in out.output and "Type yes" not in out.output
    assert cfg(here)["slurm"]["max_jobs"] == 8
    out = menu("3", SLURM["max_jobs"], "1", "1", "0", "0", "0", "0")                     # where? no answer
    assert cfg(here)["slurm"]["max_jobs"] == 8
    # a switch that is on here can be turned on for all folders, with the word
    CliRunner().invoke(walls, ["config", "set", "slurm.enabled", "true"])
    out = menu("3", SLURM["enabled"], "1", "2", "", "0", "0", "0")
    assert "boxes can submit jobs in your name" in out.output and cfg()["slurm"]["enabled"] is False
    # back to the value for all folders
    out = menu("3", SLURM["max_jobs"], "2", "1", "0", "0", "0")
    assert "$ walls config unset slurm.max_jobs" in out.output and cfg(here)["slurm"]["max_jobs"] == 2
    # a setting for all folders only is not asked about
    out = menu("1", NET["limit"], "0", "0")
    assert "Where should it count?" not in out.output and cfg()["apptainer"]["network"] == "relay"


def test_folders_are_checked_shown_in_full_and_removed_where_they_are_written(env: dict, tmp_path: Path) -> None:
    data = tmp_path / "shared" / "data"
    data.mkdir()
    out = menu("2", "4", str(tmp_path / "shared" / "nothing"), "yes", "0", "0")
    assert "is not a folder that exists" in out.output and "Type yes" not in out.output
    out = menu("2", "4", str(data), "", "0", "0")
    question = out.output.index("Type yes to change it")
    assert out.output.index(f"$ walls config add --global mounts.rw -- {data}") < question
    assert out.output.index(f"The folder: {data}, to read and write.") < question
    assert out.output.index("For boxes of all folders.") < question and cfg()["mounts"]["rw"] == []
    out = menu("2", "4", str(data), "yes", "0", "0")
    assert cfg()["mounts"]["rw"] == [str(data)], out.output
    # a folder that has it for itself must not hide that adding it for all folders weakens
    W.add(env["proj"], "folder")
    other = tmp_path / "shared" / "other"
    other.mkdir()
    CliRunner().invoke(walls, ["config", "add", "mounts.rw", str(other)])
    out = menu("2", "4", str(other), "2", "", "0", "0")
    assert "boxes can change and delete everything in the new folders" in out.output
    assert cfg()["mounts"]["rw"] == [str(data)]
    # removal says where each entry is written and removes it there, without a question
    out = menu("2", "2", "2", "0", "0", "0", "0")
    assert f"{data}   (for all folders)" in out.output and f"{other}   (for this folder)" in out.output
    out = menu("2", "2", "2", number(out.output, f"{other}   (for this folder)"), "0", "0", "0")
    assert f"$ walls config remove mounts.rw -- {other}" in out.output and "removed 1 value" in out.output
    assert cfg(str(env["proj"]))["mounts"]["rw"] == [str(data)] and "Type yes" not in out.output


def test_built_in_entries_stay_and_a_folder_s_list_of_partitions_is_whole(env: dict) -> None:
    first = menu("8")
    group = number(first.output, S.GROUPS["folders"])
    inside = menu("8", group)
    out = menu("8", group, number(inside.output, S.SETTINGS["path.exclude"].label), "2", "0", "0", "0", "0")
    assert "/bin   (built in: stays)" in out.output and "Nothing here can be removed." in out.output
    CliRunner().invoke(walls, ["config", "set", "slurm.partitions", "short", "normal", "--global"])
    W.add(env["proj"], "folder")
    out = menu("3", SLURM["partitions"], "1", "gpu", "1", "yes", "0", "0", "0")
    assert "$ walls config set slurm.partitions -- short normal gpu" in out.output
    assert cfg(str(env["proj"]))["slurm"]["partitions"] == ["short", "normal", "gpu"]


def test_settings_that_switch_a_check_off_are_shown_with_their_command_only(env: dict) -> None:
    first = menu("8")
    group = number(first.output, S.GROUPS["advanced"])
    inside = menu("8", group)
    key = "install.allow_writable"
    out = menu("8", group, number(inside.output, S.SETTINGS[key].label), "1", "yes", "0", "0", "0", "0")
    assert "Not changed in the menu" in out.output and f"walls config set {key} VALUE --global" in out.output
    assert cfg()["install"]["allow_writable"] is False and "(by command)" in inside.output


def test_every_setting_has_a_screen(env: dict) -> None:
    first = menu("8")
    for _group, title, keys in S.by_group():
        g = number(first.output, title)
        for i, key in enumerate(keys, 1):
            out = menu("8", g, str(i), "0", "0", "0", "0")
            assert out.exit_code == 0 and f"({key})" in out.output and "Now: " in out.output, key
    assert C.load_raw() == {}


def test_what_was_refused_offers_presets_and_never_a_name_a_box_chose(env: dict) -> None:
    import re

    assert "refused nothing so far" in menu("5", "0", "0").output
    log = R.log_path()
    log.parent.mkdir(parents=True)
    rows = ["pypi.org:443", "api.anthropic.com.evil.example:443", "\x1b]0;title\x07.example:443", "127.0.0.1:8888"]
    log.write_text("".join(json.dumps({"time": "t", "folder": "/p", "target": t, "status": 403,
                                       "reason": R.NOT_LISTED}) + "\n" for t in rows))
    out = menu("5", "0", "0")
    assert "Allow the preset python" in out.output and "\x1b" not in out.output
    assert out.output.index("What was refused\n") < out.output.index("pypi.org:443  in the preset")
    assert "To allow the preset" not in out.output and "Run 'walls net" not in out.output
    chosen = [ln for ln in out.output.splitlines() if re.match(r"\s+\d+\. ", ln)]
    assert len(chosen) >= 2 and not any("evil.example" in ln or "127.0.0.1" in ln for ln in chosen)
    out = menu("5", "1", "", "0", "0")
    assert "Type yes to change it" in out.output and allow() == []
    out = menu("5", "1", "yes", "0", "0")
    assert "pypi.org:443" in allow()


def test_values_with_escape_sequences_and_odd_answers_are_harmless(env: dict) -> None:
    raw = C.load_raw()
    raw.setdefault("shell", {})["prompt"] = "\x1b[2J\x07evil"
    C.save_raw(raw)
    first = menu("8")
    out = menu("8", number(first.output, S.GROUPS["shell"]), "0", "0", "0")
    assert "\x1b" not in out.output and "\x07" not in out.output and "?[2J?evil" in out.output
    assert menu("²", "0").exit_code == 0                             # a digit that is no number
    # a value that starts with a dash is a value
    g = number(first.output, S.GROUPS["shell"])
    n = number(menu("8", g).output, S.SETTINGS["shell.prompt"].label)
    out = menu("8", g, n, "1", "-> ", "0", "0", "0", "0")
    assert cfg()["shell"]["prompt"] == "->", out.output


def test_in_a_box_the_menu_says_where_to_run_it(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WALLS_BOX", "1")
    out = menu("1", "2")
    assert out.exit_code != 0 and "outside the box" in out.output and "Network" not in out.output


def test_the_other_screens_run_their_commands(env: dict) -> None:
    out = menu("6", "0")
    assert "$ walls doctor" in out.output
    out = menu("7", "0", "0")
    assert "Claude Code is not installed" in out.output and "srun --pty walls -- claude" in out.output
    assert "Install Claude Code" in out.output
    out = menu("4", "0")
    assert "(the same, with the command of the box: walls --dry-run)" in out.output
    assert "# command:" not in out.output and "export PATH" not in out.output
    out = menu("1", NET["show"], "0", "0")
    assert "$ walls net list" in out.output and "Boxes reach:" in out.output
    for cut in range(1, 9):                                               # the answers end anywhere: it ends
        assert menu(*["1", NET["python"], "yes", "3", "2", "1", "9", "x"][:cut]).exit_code == 0
