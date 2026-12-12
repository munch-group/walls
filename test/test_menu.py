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


def test_a_preset_is_allowed_by_its_command_which_is_shown(env: dict) -> None:
    first = menu("1")
    out = menu("1", number(first.output, "Allow python"), "0", "0")
    assert "$ walls net allow python" in out.output and "added to network.allow (global)" in out.output
    assert set(PR.PRESETS["python"].entries) <= set(cfg()["network"]["allow"])
    assert "Remove python" in out.output                                # the screen after the change
    # github keeps the question of the command line: Enter alone does not add it
    out = menu("1", number(first.output, "Allow github"), "", "0", "0")
    assert "Allow it?" in out.output and "github.com:443" not in cfg()["network"]["allow"]
    out = menu("1", number(first.output, "Allow github"), "y", "0", "0")
    assert "github.com:443" in cfg()["network"]["allow"]


def test_a_host_is_typed_and_refusals_are_the_command_s(env: dict) -> None:
    first = menu("1")
    n = number(first.output, "Allow another host")
    out = menu("1", n, "127.0.0.1:8888", "0", "0")
    assert "an address, not a name" in out.output and cfg()["network"]["allow"] == []
    out = menu("1", n, "pyton", "0", "0")
    assert "did you mean python?" in out.output
    out = menu("1", n, "example.org", "", "0", "0")                      # not known to walls: asked, default no
    assert "Allow it?" in out.output and cfg()["network"]["allow"] == []
    out = menu("1", n, "example.org", "y", "0", "0")
    assert cfg()["network"]["allow"] == ["example.org:443"]
    out = menu("1", number(out.output, "Remove a host from the list"), "1", "0", "0")
    assert "$ walls net remove example.org:443" in out.output and cfg()["network"]["allow"] == []


def test_weakening_the_wall_takes_the_word_yes(env: dict) -> None:
    CliRunner().invoke(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    first = menu("1")
    n = number(first.output, "No limits")
    for answer in ("", "y", "ye", "no"):
        out = menu("1", n, answer, "0", "0")
        assert "This weakens the wall: boxes reach everything this machine reaches" in out.output
        assert "Nothing was changed." in out.output and cfg()["apptainer"]["network"] == "relay", answer
    out = menu("1", n, "yes", "0", "0")
    assert "$ walls config set apptainer.network host --global" in out.output
    assert cfg()["apptainer"]["network"] == "host"
    # the other way gives nothing away: no question
    out = menu("1", number(out.output, "Limit boxes to the list"), "0", "0")
    assert "weakens" not in out.output and cfg()["apptainer"]["network"] == "relay"


def test_slurm_on_and_a_limit(env: dict) -> None:
    out = menu("3", "1", "1", "yes", "0", "0", "0")                       # Slurm jobs from a box: turn it on
    assert "boxes can submit jobs in your name" in out.output and cfg()["slurm"]["enabled"] is True
    assert "$ walls config set slurm.enabled true --global" in out.output and "Slurm jobs from a box: on" in out.output
    out = menu("3", "2", "1", "2", "0", "0", "0")                         # fewer jobs at once: no question
    assert cfg()["slurm"]["max_jobs"] == 2 and "weakens" not in out.output
    out = menu("3", "2", "1", "8", "", "0", "0", "0")                     # more: Enter alone does not write
    assert "boxes can have more jobs at once" in out.output and cfg()["slurm"]["max_jobs"] == 2
    out = menu("3", "3", "1", "not a time", "0", "0", "0")                # the command's check
    assert cfg()["slurm"]["max_time"] == "00:15:00" and "is not a time limit walls accepts" in out.output
    assert "weakens" not in out.output


def test_where_a_change_counts_is_asked_in_a_walled_folder_only(env: dict) -> None:
    out = menu("3", "2", "1", "2", "0", "0", "0")
    assert "Where should it count?" not in out.output and "counts for all folders" in out.output
    assert C.load_raw()["slurm"]["max_jobs"] == 2
    W.add(env["proj"], "folder")
    out = menu("3", "2", "1", "3", "1", "yes", "0", "0", "0")             # this folder only; 3 > 2 takes the word
    assert "Where should it count?" in out.output and "$ walls config set slurm.max_jobs 3\n" in out.output
    assert C.load_raw()["slurm"]["max_jobs"] == 2 and cfg(str(env["proj"]))["slurm"]["max_jobs"] == 3
    out = menu("3", "2", "1", "1", "0", "0", "0", "0")                    # asked where, left without an answer
    assert cfg(str(env["proj"]))["slurm"]["max_jobs"] == 3
    # a setting for all folders only is not asked about
    out = menu("1", "1", "0", "0")
    assert "Where should it count?" not in out.output and cfg()["apptainer"]["network"] == "relay"


def test_a_folder_a_box_can_write_takes_the_word(env: dict, tmp_path: Path) -> None:
    data = tmp_path / "shared" / "data"
    data.mkdir()
    out = menu("2", "4", str(data), "", "0", "0")
    assert "boxes can change and delete everything in the new folders" in out.output and cfg()["mounts"]["rw"] == []
    out = menu("2", "4", str(data), "yes", "0", "0")
    assert cfg()["mounts"]["rw"] == [str(data)], out.output
    assert f"$ walls config add mounts.rw {data} --global" in out.output
    out = menu("2", "2", "2", "1", "0", "0", "0")                         # the list's own screen: remove it
    assert cfg()["mounts"]["rw"] == [] and "weakens" not in out.output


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
        inside = menu("8", g)
        for i, key in enumerate(keys, 1):
            out = menu("8", g, str(i), "0", "0", "0", "0")
            assert out.exit_code == 0 and f"({key})" in out.output and "Now: " in out.output, key
    assert C.load_raw() == {}


def test_what_was_refused_offers_presets_and_never_a_name_a_box_chose(env: dict) -> None:
    assert "refused nothing so far" in menu("5", "0", "0").output
    log = R.log_path()
    log.parent.mkdir(parents=True)
    rows = ["pypi.org:443", "api.anthropic.com.evil.example:443", "\x1b]0;title\x07.example:443", "127.0.0.1:8888"]
    log.write_text("".join(json.dumps({"time": "t", "folder": "/p", "target": t, "status": 403,
                                       "reason": R.NOT_LISTED}) + "\n" for t in rows))
    out = menu("5", "0", "0")
    assert "Allow the preset python" in out.output and "\x1b" not in out.output
    import re
    chosen = [ln for ln in out.output.splitlines() if re.match(r"\s+\d+\. ", ln)]
    assert len(chosen) >= 2
    assert not any("evil.example" in ln or "127.0.0.1" in ln for ln in chosen)
    out = menu("5", "1", "0", "0")
    assert "$ walls net allow python" in out.output and "pypi.org:443" in cfg()["network"]["allow"]


def test_values_with_escape_sequences_are_shown_harmless(env: dict) -> None:
    raw = C.load_raw()
    raw.setdefault("slurm", {})["account"] = "ok"
    raw.setdefault("shell", {})["prompt"] = "\x1b[2J\x07evil"
    C.save_raw(raw)
    out = menu("8", "4", "0", "0", "0")
    assert "\x1b" not in out.output and "\x07" not in out.output and "?[2J?evil" in out.output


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
    assert "(the same: walls --dry-run)" in out.output and "# command:" not in out.output
    out = menu("1", number(menu("1").output, "Show the list"), "0", "0")
    assert "$ walls net list" in out.output and "Boxes reach:" in out.output
