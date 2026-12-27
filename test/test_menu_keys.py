"""walls permissions at a terminal: the arrow keys, what is drawn, and the terminal put back."""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from walls import config as C
from walls import menu as M

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ptymenu as T  # noqa: E402
from ptymenu import DOWN, ENTER, LEFT, RIGHT, UP  # noqa: E402

NOISE = [b"\x1b[24;80R", b"\x1b[?1;2c", b"\x1b]11;rgb:0000/0000/0000\x07", b"\x1b]0;title\x1b\\", b"\x1b[200~",
         b"\x1b[1;5A", b"\x1bOP", b"\x1bx", b"x", b"7", b"\x7f", b"\t"]


def decoded(data: bytes, n: int) -> list:
    r, w = os.pipe()
    try:
        os.write(w, data)
        keys = M.Keys(r)
        return [keys.read() for _ in range(n)]
    finally:
        os.close(r)
        os.close(w)


def test_the_keys() -> None:
    assert decoded(b"\x1b[A\x1b[B\x1b[C\x1b[D\r\n kjhlqb\x04", 14) == [
        "up", "down", "right", "left", "enter", "enter", "enter", "up", "down", "left", "right", "leave", "leave", "end"]
    assert decoded(b"\x1bOA\x1bOB\x1bOC\x1bOD", 4) == ["up", "down", "right", "left"]      # as some terminals send them


def test_what_is_no_arrow_is_dropped_whole() -> None:
    """An answer of the terminal, a function key or a paste's bracket moves nothing and chooses nothing."""
    for junk in NOISE:
        assert decoded(junk + b"\x1b[B", 2) == ["", "down"], junk
    assert decoded(b"".join(NOISE) + b"\r", len(NOISE) + 1) == [""] * len(NOISE) + ["enter"]


def test_an_escape_sequence_in_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    def pieces(gap: float, wait: float) -> list:
        monkeypatch.setattr(M, "ESC_WAIT", wait)
        r, w = os.pipe()

        def write() -> None:
            for b in b"\x1b[B":
                os.write(w, bytes([b]))
                time.sleep(gap)
            os.write(w, b"\r")

        thread = threading.Thread(target=write)
        thread.start()
        keys = M.Keys(r)
        got = []
        while not got or got[-1] != "enter":
            got.append(keys.read())
        thread.join()
        os.close(r)
        os.close(w)
        return got

    assert pieces(0.02, 0.3) == ["down", "enter"]
    # further apart than the wait: the arrow is lost, and its pieces are no other key
    assert set(pieces(0.15, 0.03)) == {"", "enter"}
    with pytest.raises(EOFError):                                     # the terminal is gone
        r, w = os.pipe()
        os.close(w)
        try:
            M.Keys(r).read()
        finally:
            os.close(r)


@pytest.fixture
def at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Start the menu on a pseudo-terminal, with a home and a settings folder of the test's own."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))             # for the test's own look at the settings
    started = []

    def start(*args: str, **kw) -> T.Menu:
        menu = T.local(str(home / ".walls"), str(proj), *args, home=str(home), **kw)
        started.append(menu)
        return menu

    yield start
    for menu in started:
        menu.close()
        os.close(menu.fd)


def cfg(everywhere: bool = False) -> dict:
    """What holds for boxes of the test's folder, or (*everywhere*) for all folders."""
    proj = Path(os.environ["WALLS_HOME"]).parents[1] / "shared" / "proj"
    return C.effective(C.load_raw(), None if everywhere else proj)


PAUSE = "Enter: back to the menu"


def test_moving_ticking_and_leaving(at) -> None:
    m = at()
    first = m.until("Show what was refused")
    assert first.startswith("\n  Permissions for box in proj\n")                                                 # alone on its screen
    assert "> Network      same network as this machine" in first and "\x1b[1;96m" in m.out.decode()
    assert "↑↓ move   Enter choose   → open   q quit" in first
    assert "  Show what was refused" in first and "Type a number" not in first
    net = m.send(RIGHT, then="Network\n")
    assert "> (x) Same network as this machine" in net and "  ( ) No network" in net
    assert "  ( ) Only the hosts on the list   (nothing yet: Claude needs the preset claude)   →\n" in net
    assert "edit the list" not in net                        # the line of keys says it, on that row
    assert net.startswith("\n  Network\n") and "Show what was refused" not in net     # only this screen
    net = m.send(DOWN, DOWN, ENTER, then="New value apptainer.network = relay written to")   # narrower: no question
    assert cfg()["apptainer"]["network"] == "relay"
    assert net.startswith("\n  Network\n") and "> (x) Only the hosts" in net          # the menu at once, no page between
    assert "$ walls" not in net and "walls config" not in net and PAUSE not in net     # and no command
    lines = net.rstrip("\n").splitlines()                                              # below the line of keys
    keys_at = next(n for n, ln in enumerate(lines) if "move   Enter" in ln)
    below = " ".join(ln.strip() for ln in lines[keys_at + 1:])
    assert lines[keys_at + 1] == "" and "/.walls/config.toml. Counts for boxes started from now on." in below
    assert b"\x1b[92mNew value apptainer.network = relay" in m.out                     # highlighted
    moved = m.send(UP, then="> ( ) No network").rstrip("\n").splitlines()              # the next key takes it away,
    assert "New value" not in "\n".join(moved) and len(moved) == keys_at + 1          # and nothing above it moves
    assert moved[:keys_at] == [ln.replace("  > (x) Only", "    (x) Only").replace("    ( ) No network", "  > ( ) No network")
                               for ln in lines[:keys_at]]
    net = m.send(DOWN, then="> (x) Only the hosts")
    hosts = m.send(ENTER, then="Hosts on the list")                                    # what holds opens its list
    assert "> [ ] claude" in hosts and "  Add another host" in hosts and PAUSE not in hosts
    asked = m.send(DOWN, b" ", then="No, do not allow them")                           # space ticks as Enter does
    time.sleep(0.7)      # keys in the first half second of the question are dropped
    assert asked.startswith("\n  Allow the hosts of 'python'?\n") and "$ walls" not in asked   # a screen of its own
    assert "Anyone can publish a package on PyPI." in asked and "It allows: files.pythonhosted.org, pypi.org" in asked
    rule = "  " + "=" * 97                                                                 # as wide as the text
    framed = re.search(rf"\n\n{rule}\n(.*)\n{rule}\n", asked, re.S)                 # stands out; starts on No
    assert re.sub(r"\s+", " ", framed.group(1)) == (
        " Yes, I know these 2 hosts and that having Claude connect to them is in my best interest. "
        "> No, do not allow them")
    assert cfg()["network"]["allow"] == []
    hosts = m.send(ENTER, then="> [ ] python")                                         # No: the list again, unchanged
    assert hosts.startswith("\n  Hosts on the list\n") and cfg()["network"]["allow"] == []
    m.send(ENTER, UP, ENTER, then="No, do not allow them")                             # typed ahead of the question:
    time.sleep(0.8)                                                                    # dropped, nothing allowed
    assert cfg()["network"]["allow"] == [] and "No, do not allow them" in m.screen()
    hosts = m.send(UP, ENTER, then="Added files.pythonhosted.org, pypi.org to network.allow; written to")   # Yes
    assert set(cfg()["network"]["allow"]) == {"pypi.org:443", "files.pythonhosted.org:443"}
    assert hosts.startswith("\n  Hosts on the list\n") and "> [x] python" in hosts and "$ walls" not in hosts
    assert "Counts for boxes started from now on. Quit Claude (/exit) and close its box" in " ".join(hosts.split())
    said = m.send(ENTER, then="Removed files.pythonhosted.org, pypi.org from network.allow; written to")   # the tick taken away
    assert "> [ ] python" in said and cfg()["network"]["allow"] == [] and PAUSE not in said
    m.send(UP, UP, then="> Show the list in full")                                   # up from the top: the last row
    net = m.send(LEFT, then="Network\n")
    assert "Hosts on the list" not in net
    m.send(LEFT, then="Show what was refused")
    assert m.send(LEFT).startswith("\n  Permissions for box in proj")                    # the left arrow does not quit
    m.send(b"q")
    assert m.close(nudge=False) == 0 and m.restored()
    last = m.screen()                                                                  # once it has ended, not a moment after q
    # after the menu, the terminal shows what was written, in order, and neither a menu nor a command
    for line in ("New value apptainer.network = relay written to", "Added files.pythonhosted.org, pypi.org to network.allow",
                 "Removed files.pythonhosted.org, pypi.org from network.allow"):
        assert line in last, line
    assert "Hosts on the list" not in last and PAUSE not in last and "$ walls" not in last
    assert last.index("New value apptainer") < last.index("Added files") < last.index("Removed files")
    assert m.out.count(b"\x1b[?1049h") == m.out.count(b"\x1b[?1049l") == 1          # the menu's screen is left once: at the end


def test_a_change_that_weakens_is_asked_on_a_screen_of_its_own(at) -> None:
    """Every question before a change is yes or no by arrow keys, for this folder, and nothing asks where it counts."""
    m = at()
    m.until("Show what was refused")
    m.send(DOWN, DOWN, DOWN, RIGHT, then="Slurm jobs from a box")
    asked = m.send(ENTER, then="No, leave it as it is")
    assert asked.startswith("\n  Weaken the wall of this folder?\n") and "$ walls" not in asked
    assert "Slurm jobs from a box (slurm.enabled): now off, afterwards on." in asked
    assert "This weakens the wall: boxes can submit jobs in your name" in asked
    assert "For boxes started in this folder" in asked and "The command" not in asked and "walls config" not in asked
    assert "  Yes, I know what this lets a box do and that it is in my best interest.\n  > No, leave it" in asked
    assert "Where should it count?" not in asked and "Type yes" not in asked
    time.sleep(0.7)
    back = m.send(ENTER, then="> Slurm jobs from a box")                                # No: the list, unchanged
    assert back.startswith("\n  Slurm jobs\n") and cfg()["slurm"]["enabled"] is False
    assert re.search(r"> Slurm jobs from a box +off +→\n", back) and "[ ]" not in back    # a switch says its value
    assert "Enter switch on (asked first)   → more" in back
    m.send(ENTER, then="No, leave it as it is")
    time.sleep(0.7)
    on = m.send(UP, ENTER, then="New value slurm.enabled = on written to")
    assert "$ walls" not in on and "Type yes" not in on and PAUSE not in on
    assert cfg()["slurm"]["enabled"] is True and cfg(everywhere=True)["slurm"]["enabled"] is False
    assert re.search(r"> Slurm jobs from a box +on +→\n", on) and "Enter switch off   → more" in on
    assert re.search(r"\n      Longest time of a job +00:15:00 +→\n", on)                  # a limit: set in, its value in the column
    m.send(LEFT, b"q")
    assert m.close() == 0


def test_keys_sent_all_at_once_and_noise_between_them(at) -> None:
    m = at()
    m.until("Show what was refused")
    os.write(m.fd, b"".join([RIGHT, DOWN, DOWN, ENTER]))                                # a paste, or a slow line
    m.until("New value apptainer.network = relay")
    assert cfg()["apptainer"]["network"] == "relay"
    os.write(m.fd, b"".join([RIGHT, DOWN, DOWN]))
    m.until("> [ ] conda")
    for junk in NOISE:
        m.send(junk, UP if junk == NOISE[0] else b"")
    screen = m.send(then="> [ ] python")
    assert cfg()["network"]["allow"] == [] and "Type yes" not in screen
    m.send(b"q", b"q", b"q")
    assert m.close() == 0 and m.restored()


def test_a_list_longer_than_the_terminal_is_shown_in_part(at) -> None:
    m = at(size=(14, 80))
    m.until("q quit")
    m.send(DOWN, DOWN, DOWN, RIGHT, then="Slurm jobs from a box")
    screen = "\n".join(m.screen().splitlines()[-14:])
    assert "    ..." in screen and "> Slurm jobs from a box" in screen and "Days a finished job" not in screen
    assert all(len(line) < 80 for line in m.screen().splitlines())                     # a long text is folded
    m.send(UP, then="> Slurm in a box that shares the machine's processes")
    screen = "\n".join(m.screen().splitlines()[-14:])
    assert "    ..." in screen and "Slurm jobs from a box" not in screen
    assert screen.count("Slurm jobs\n") == 1                                           # drawn over, not below
    assert len(m.screen().splitlines()) <= 14                                          # all of it fits the terminal
    m.send(LEFT, b"q")
    assert m.close() == 0


def test_the_terminal_is_put_back_when_the_menu_is_ended(at) -> None:
    m = at()
    m.until("Show what was refused")
    assert not m.restored()                                                            # keys are read one by one
    m.send(b"\x03")
    assert m.close(nudge=False) == 0 and m.restored() and m.out.endswith(b"\x1b[?1049l\r\n")
    m = at()
    m.until("Show what was refused")
    os.kill(m.pid, signal.SIGTERM)
    status = None
    for _ in range(300):                                                               # until it has ended, not a set time
        pid, status = os.waitpid(m.pid, os.WNOHANG)
        if pid:
            break
        if not m.read(0.1):
            time.sleep(0.1)
    m.read(0.3)
    assert status == signal.SIGTERM                                                    # ended by the signal, as asked
    assert m.restored() and m.out.endswith(b"\x1b[?1049l")
    m = at()
    m.until("Show what was refused")
    m.send(b"\x04")                                                                    # the end of input
    assert m.close(nudge=False) == 0 and m.restored()


def test_numbers_where_keys_cannot_be_used_and_when_asked_for(at) -> None:
    for start in (lambda: at("--numbers"), lambda: at(term="dumb"), lambda: at(size=(8, 80))):
        m = start()
        screen = m.until("Choose:")
        assert "   1. Network" in screen and b"\x1b[" not in m.out
        screen = m.send(b"1\r", then="Edit the list")
        assert "   1. (x) Same network as this machine" in screen
        m.send(b"0\r", b"0\r")
        assert m.close() == 0


def test_no_colour_when_asked(at, monkeypatch: pytest.MonkeyPatch) -> None:
    m = at(env={"NO_COLOR": "1"})
    screen = m.until("Show what was refused")
    assert "> Network" in screen and b"\x1b[1" not in m.out and b"\x1b[0m" not in m.out
    m.send(LEFT)
    assert m.close() == 0


def test_the_colours_follow_the_background_of_the_terminal(at, monkeypatch: pytest.MonkeyPatch) -> None:
    def colours(env: dict, answer: bytes = b"") -> bytes:
        m = at(env=env)
        if answer:
            time.sleep(0.1)                                              # typed ahead of the question or after it
            os.write(m.fd, answer)
        m.until("Show what was refused")
        m.send(b"q")
        assert m.close() == 0 and m.restored()
        return m.out

    title, cursor = b"m" + b"Permissions for box in proj", b"m" + b"> Network"
    dark = colours({})                                                   # COLORFGBG of the tests: dark
    assert b"\x1b[1;96" + title in dark and b"\x1b[1;96" + cursor in dark and b"\x1b]11;?" not in dark
    light = colours({"COLORFGBG": "0;default;15"})
    assert b"\x1b[1;34" + title in light and b"\x1b[1;34" + cursor in light
    asked = colours({"COLORFGBG": ""}, b"\x1b]11;rgb:ffff/ffff/e0e0\x1b\\\x1b[?62;22c")       # the terminal says it
    assert b"\x1b]11;?\x07\x1b[c" in asked and b"\x1b[1;34" + title in asked
    asked = colours({"COLORFGBG": ""}, b"\x1b]11;rgb:1e/1e/2e\x07\x1b[?1;2c")
    assert b"\x1b[1;96" + title in asked
    unknown = colours({"COLORFGBG": ""}, b"\x1b[?1;2c")                  # a terminal that does not know the question
    assert b"\x1b[1;36" + title in unknown
    assert b"\x1b[1;36" + title in colours({"COLORFGBG": ""})           # and one that answers nothing
    monkeypatch.setitem(M.COLORS, "title", M.Color(dark="38;5;208", light="35", unknown="1"))
    assert M._paint("x", "title") == "x"                                # not styled: as it is
    monkeypatch.setattr(M._Mode, "styled", True)
    monkeypatch.setattr(M._Mode, "background", "dark")
    assert M._paint("x", "title") == "\x1b[38;5;208mx\x1b[0m" and M._paint("x") == "x"
    assert M._shade(1, 1, 0.9) == "light" and M._shade(0.1, 0.1, 0.2) == "dark"


def test_the_cursor_stays_on_its_row_and_what_holds_already_does_nothing(at) -> None:
    m = at()
    m.until("Show what was refused")
    net = m.send(RIGHT, then="Network\n")
    same = m.send(ENTER)                                                # (x) Same network: it holds already
    assert same.startswith("\n  Network\n") and PAUSE not in same and "It is so already" not in same
    m.send(LEFT, then="Show what was refused")
    m.send(DOWN, DOWN, DOWN, DOWN, RIGHT, then="Variables\n")
    assert "> Add a variable" in m.screen() and "  [x] TERM             built in" in m.screen()     # fixed rows: not to choose
    m.send(ENTER, then="Name of the variable")
    m.send(b"LANG\r", then="No, leave it as it is")
    time.sleep(0.7)
    after = m.send(UP, ENTER, then="Added LANG to shell.env_pass; written to")
    assert "[x] LANG" in after
    assert "> Add a variable" in after                                # not the row that took its place in the list
    assert "untick" not in after and "Enter choose" in after            # the hint is of the row the cursor is on
    assert "Enter untick" in m.send(UP, then="> [x] LANG")
    m.send(LEFT, then="Show what was refused")
    last = m.send(b"q")
    assert m.close() == 0 and "Added LANG to shell.env_pass; written to" in last and "$ walls" not in last


def test_in_a_narrow_terminal_rows_and_text_are_folded_not_cut(at) -> None:
    m = at(size=(40, 60))
    m.until("Show what was refused")
    m.send(RIGHT, then="Network\n")
    m.send(DOWN, DOWN, RIGHT, then="Show the list in full")
    lines = m.screen().splitlines()
    assert max(len(ln) for ln in lines) <= 59
    row = next(i for i, ln in enumerate(lines) if "[ ] conda" in ln)
    assert "Anaconda's own)" in lines[row] + lines[row + 1]                             # whole, on two lines
    assert lines[row + 1].startswith(" " * 6) and not lines[row + 1].startswith("  [")  # under its own words
    asked = m.send(DOWN, DOWN, ENTER, then="No, do not allow them").splitlines()
    assert max(len(ln) for ln in asked) <= 59 and "  " + "=" * 57 in asked
    yes = next(i for i, ln in enumerate(asked) if "Yes, I know these 4 hosts" in ln)
    assert asked[yes + 1].startswith("    ") and "interest." in asked[yes + 1] + asked[yes + 2]
    time.sleep(0.7)
    m.send(ENTER, then="> [ ] conda")
    m.send(LEFT, LEFT, b"q")
    assert m.close() == 0


def test_a_text_longer_than_the_screen_is_shown_a_screen_at_a_time(at) -> None:
    m = at(size=(12, 50))                                                              # ten lines of text at a time
    m.until("q quit")
    m.send(DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, ENTER, then="q: enough")
    first = m.screen()
    assert "cannot mount" in first and "walls run --dry-run" not in first and PAUSE not in first
    assert max(len(ln) for ln in first.splitlines() if "/" not in ln) <= 49             # folded; a path is left whole
    m.send(b"q", then=PAUSE)                                                            # enough: the rest is not said
    assert "walls run --dry-run" not in m.screen() and "q: enough" not in m.screen()        # the line of keys is taken away
    m.send(ENTER, then="> Show what a box started here is allowed")
    m.send(ENTER, then="q: enough")
    m.send(ENTER, then=PAUSE)                                                           # Enter: the next part
    assert PAUSE in m.screen() and "q: enough" not in m.screen() and "walls run --dry-run" not in m.screen()
    m.send(ENTER, then="> Show what a box started here is allowed")
    m.send(b"q")
    assert m.close(nudge=False) == 0 and m.restored()


def test_a_long_host_name_does_not_push_the_columns_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows with a value make the column of labels; a row with a note alone has it right after its own label."""
    monkeypatch.setattr(M._Mode, "arrows", True)
    all_folders = "set for all folders"
    rows = [M.Row("check", "claude", on=True, value="Claude Code itself", note=all_folders),
            M.Row("check", "python", on=True, value="Python packages (PyPI)", note=all_folders),
            M.Row("check", "conda", on=True, value="conda packages (conda-forge, bioconda, Anaconda's own)", note=all_folders),
            M.Row("check", "github", value="GitHub: download, and upload", note="a box asked for it", act=lambda: None),
            M.Row("check", "literature", value="Papers: PubMed, Europe PMC, preprints, citations", act=lambda: None),
            M.Row("check", "http-intake.logs.us5.datadoghq.com", note="a box asked for it; not known to walls",
                  act=lambda: None)]
    lines = ["".join(text for text, _kind in parts) for parts, _i, _hang in M._body(rows, 95)]
    assert all(len(parts) > 1 for parts, _i, _hang in M._body(rows, 95))                  # no row is folded
    assert len({line.index(word) for line, word in zip(lines, ("Claude Code", "Python pack", "conda pack", "GitHub:",
                                                               "Papers:"))}) == 1          # the values in one column
    assert len({line.index(word) for line, word in zip(lines[:4], (all_folders,) * 3 + ("a box asked",))}) == 1
    assert lines[5] == "[ ] http-intake.logs.us5.datadoghq.com   a box asked for it; not known to walls"
    assert max(len(line) for line in lines) <= 95
    narrow = M._body(rows, 70)                    # too narrow for all: the two longest rows are folded,
    assert [len(parts) for parts, _i, _hang in narrow] == [3, 3, 1, 3, 2, 1]             # the others stay in columns


def test_hosts_a_box_asked_for_are_a_list_of_their_own_below_the_others(at) -> None:
    from walls import relay as R

    proj = Path(os.environ["WALLS_HOME"]).parents[1] / "shared" / "proj"
    log = R.log_path()
    log.parent.mkdir(parents=True)
    long = "a-very-long-name-of-a-host-that-a-box-asked-for.logs.us5.example.com"
    log.write_text("".join(json.dumps({"time": "t", "folder": C.folder_key(proj), "target": t + ":443", "status": 403,
                                       "reason": R.NOT_LISTED}) + "\n" for t in (long, "zenodo.org")))
    m = at()
    m.until("Show what was refused")
    hosts = m.send(RIGHT, DOWN, DOWN, RIGHT, then="Add another host")
    block = f"\n\n    {M.ASKED_HEADING}\n    [ ] {long}\n    [ ] zenodo.org\n\n    Add another host\n"
    assert block in hosts and "not known to walls" not in hosts            # the names alone, as long as they are
    assert hosts.index("[ ] pathways") < hosts.index(M.ASKED_HEADING)
    assert b"\x1b[1m  " + M.ASKED_HEADING.encode() in m.out                 # the heading stands out
    for _ in range(8):
        m.send(DOWN)
    asked = m.send(ENTER, then="No, do not allow zenodo.org")              # the heading is passed over by the cursor
    time.sleep(0.7)
    after = m.send(UP, ENTER, then="Added zenodo.org to network.allow")
    assert after.index("[x] zenodo.org") < after.index(M.ASKED_HEADING)    # allowed: in the list above
    assert "zenodo.org" not in after.split(M.ASKED_HEADING)[1].split("Add another host")[0]
    assert "added by hand" in after
    m.send(LEFT, LEFT, b"q")
    assert m.close() == 0
