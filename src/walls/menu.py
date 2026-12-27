"""``walls permissions``: the common settings as lists to move in and tick.

Every screen is a title, a few lines of text and rows.  A row that holds
state shows it: ``(x)`` for the one of several that counts, ``[x]`` for
what is switched on.  Rows that do something else are a block of their
own, each with a ``*``.  At a terminal the arrow keys move, Enter chooses,
the right arrow opens what a row leads to and the left arrow goes back.
The menu is drawn on the terminal's other screen, alone.  After a change
one line below the menu says what was written and where; those lines are
what the terminal shows after the menu.  What takes reading (a refusal,
what a box is allowed) is on a cleared page until Enter.
Without a terminal (a pipe, a script, ``TERM=dumb``) and with
``--numbers`` the same rows are numbered and a number and Enter chooses.

The keys are read in the terminal's cbreak mode with the standard library
only.  An escape sequence that is not an arrow is dropped whole, and an
escape alone does nothing, so a sequence that arrives in pieces moves
nothing by mistake.  A key can still be lost on a bad line; what protects
then is the rule below, not the decoding.

The menu holds no rule of its own.  Every change is made by running the
``walls`` command that does it: validation and scope are the ones of the
command line.  The menu does not show those commands: it says what was
changed.  What a change gives away comes from the table of settings
(`walls.settings`); a change that weakens the wall is asked for first,
with what it names and for which folders, and written only after a yes
(with numbers: the word ``yes``).
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import select
import shutil
import signal
import sys
import textwrap
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import click

from . import config as C
from . import settings as S

#: Returned by an action to leave the screen it was chosen on.
BACK = object()

#: Said after a change, behind what was written and where.
FROM_NOW_ON = "Counts for boxes started from now on."
#: Said with it after a change of the hosts a box reaches, when boxes are limited to them.
START_AGAIN = ("Quit Claude (/exit) and close its box, then start it the way you did before with --continue "
               "added (claude --continue).")
#: Above the hosts that boxes asked for and that are in no preset, on the list of hosts.
ASKED_HEADING = "A box asked for these; walls does not know them:"
#: The most lines the line below the menu takes when it is folded.
STATUS_LINES = 4



@dataclass(frozen=True)
class Color:
    """How one kind of text of the menu is drawn, by the background of the terminal.

    Each value holds SGR parameters, the part between ``ESC [`` and ``m``:
    ``"1;34"`` is bold blue, ``"38;5;208"`` a colour of the 256, ``""`` the
    terminal's own text colour.
    """

    #: On a dark background.
    dark: str
    #: On a light background.
    light: str
    #: Where the background could not be found out: a colour that can be read on both.
    unknown: str


#: The colours of the menu, by what is drawn. Change them here. The defaults are of the 16 colours every
#: terminal has and draws from its own theme.
COLORS: Dict[str, Color] = {
    "title": Color(dark="1;96", light="1;34", unknown="1;36"),      # the heading of a screen
    "text": Color(dark="", light="", unknown=""),                    # the paragraphs under it
    "row": Color(dark="", light="", unknown=""),                     # a row that can be chosen
    "cursor": Color(dark="1;96", light="1;34", unknown="1;36"),     # the row the cursor is on
    "off": Color(dark="2", light="2", unknown="2"),                  # a row that cannot be chosen
    "heading": Color(dark="1", light="1", unknown="1"),              # the words above a list of its own among the rows
    "note": Color(dark="2", light="2", unknown="2"),                 # what a row says beside its label and value
    "keys": Color(dark="2", light="2", unknown="2"),                 # the line that says what the keys do
    "status": Color(dark="92", light="32", unknown="32"),            # below the menu: what a change wrote
    "data": Color(dark="36", light="34", unknown="36"),              # in a long text: an entry of a list, a command
    "rule": Color(dark="93", light="31", unknown="33"),              # the lines around a question that stands out
}

#: What every line of a screen is set in by.
MARGIN = "  "
#: Lines a terminal needs for the empty lines above and below a heading; a lower one has the heading at its top.
AIRY = 16

#: How long the terminal is given to say what its background is, in seconds.
BACKGROUND_WAIT = 0.3

#: How long the rest of an escape sequence is waited for, in seconds.
ESC_WAIT = 0.15
#: Seconds after a question that stands out is shown in which keys are dropped:
#: what was typed before it could be read does not answer it.
POPUP_WAIT = 0.5


#: A variable with one of these in its name is said to look like a login before it is handed to a box.
SECRET_WORDS = ("TOKEN", "KEY", "SECRET", "PASS", "CREDENTIAL", "AUTH", "COOKIE")

#: The width text is folded to when the terminal's cannot be detected, and the most it is folded to.
WRAP_DEFAULT = 80
WRAP_MAX = 100

#: Titles of screens of one setting that the first screen names otherwise.
TITLES = {"shell.env_pass": "Variables", "launch.allow_shared_keyring": "Keyring", "paths.own_home": "Box home"}

#: The note of a row that holds for all folders, which the menu does not change.
ALL_FOLDERS = "set for all folders"
#: Said on a screen that has such rows.
ALL_FOLDERS_TEXT = ("Rows that are set for all folders, or built in, are shown and cannot be chosen: this menu "
                    "changes the permissions of this folder only.")

#: At most this many hosts that boxes asked for are shown as rows.
ASKED_MAX = 15


@dataclass
class Row:
    """One line of a screen.

    Attributes
    ----------
    kind
        ``radio`` (one of several counts), ``check`` (an entry of a list,
        ticked or not), ``switch`` (a setting that is on or off, said as
        its value), ``nav`` (leads to another screen), ``action`` (does
        something else), ``heading`` (the words above a list of its own
        among the rows; it has an empty line above it and cannot be
        chosen) or ``text`` (cannot be chosen).
    label
        What it says.
    act
        What Enter does; None with no `open`: the row cannot be chosen.
    on
        For ``radio`` and ``check``: whether it is marked.  None for a
        ``check`` that holds in part.
    open
        What the right arrow does: the screen the row leads to.
    open_label
        A few words for `open`, such as "edit the list": the line of keys says them when the cursor is on the row.
    value
        What the row holds now, said after the label: in one column for the rows of a screen.
    note
        Said after the label and the value, dim: where the value comes from, or what the row would do.
    indent
        Columns the row is set in from the left: a row that is a part of
        the row above it.
    quiet
        Its `act` prints nothing: the menu keeps its screen when it is
        chosen.
    """

    kind: str
    label: str
    act: Optional[Callable[[], Any]] = None
    on: Optional[bool] = False
    open: Optional[Callable[[], Any]] = None
    open_label: str = ""
    value: str = ""
    note: str = ""
    indent: int = 0
    quiet: bool = False

    @property
    def mark(self) -> str:
        """``(x)``, ``[x]`` and the like; empty for a row without state."""
        if self.kind == "radio":
            return "(x)" if self.on else "( )"
        if self.kind == "check":
            return "[-]" if self.on is None else "[x]" if self.on else "[ ]"
        return ""

    @property
    def chosen_by(self) -> Optional[Callable[[], Any]]:
        """What Enter does on the row."""
        return self.act or self.open


def nav(label: str, open: Callable[[], Any], note: str = "", value: str = "", indent: int = 0) -> Row:
    """A row that leads to another screen."""
    return Row("nav", label, open=open, note=note, value=value, indent=indent)


def held(label: str, value: str, open: Callable[[], Any], between: str = "   ") -> Row:
    """A row that leads to the screen of what it holds: *label* and, in the column of values, *value*.

    With numbers the two are one text with *between* in the middle, as the
    numbered screens have always said it.
    """
    return nav(label, open, value=value) if _Mode.arrows else nav(label + between + value, open)


def action(label: str, act: Callable[[], Any]) -> Row:
    """A row that does something; *label* says what, as an instruction."""
    return Row("action", label, act=act)


class Keys:
    """Keys from a terminal in cbreak mode.

    An escape sequence that is no arrow key is dropped whole: answers of
    the terminal to a query, function keys, a paste's brackets.
    """

    PLAIN = {b"\r": "enter", b"\n": "enter", b" ": "enter", b"\x04": "end",
             b"k": "up", b"j": "down", b"h": "left", b"l": "right", b"q": "leave", b"b": "leave"}
    ARROWS = {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}

    def __init__(self, fd: int) -> None:
        self.fd = fd
        self.buf = b""

    def _fill(self, timeout: Optional[float]) -> bool:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return False
        data = os.read(self.fd, 256)
        if not data:
            raise EOFError
        self.buf += data
        return True

    def drop(self, seconds: float) -> None:
        """Drop the keys that wait and those that come in the next *seconds*."""
        import time

        end = time.monotonic() + seconds
        self.buf = b""
        while self._fill(max(end - time.monotonic(), 0)):
            self.buf = b""
            if time.monotonic() >= end:
                break

    def _byte(self, timeout: Optional[float]) -> bytes:
        """The next byte, or nothing when none came in *timeout*."""
        if not self.buf and not self._fill(timeout):
            return b""
        b, self.buf = self.buf[:1], self.buf[1:]
        return b

    def read(self) -> str:
        """The next key: ``up``, ``down``, ``left``, ``right``, ``enter``, ``leave``, ``end`` or ``""``."""
        b = self._byte(None)
        if b != b"\x1b":
            return self.PLAIN.get(b, "")
        lead = self._byte(ESC_WAIT)
        if lead not in (b"[", b"O", b"]", b"P"):
            return ""                    # an escape alone, or with one key: nothing
        seq = b""
        while True:
            c = self._byte(ESC_WAIT)
            if not c:
                return ""
            seq += c
            if lead in (b"]", b"P"):     # a string: up to BEL or ESC backslash
                if c == b"\x07" or seq.endswith(b"\x1b\\"):
                    return ""
            elif 0x40 <= c[0] <= 0x7e:   # parameters, then one final byte
                return self.ARROWS.get(seq, "")


class _Mode:
    """How the screens are shown in this run."""

    arrows = False
    #: Whether the menu is drawn in the colours of `COLORS` (not with ``NO_COLOR``).
    styled = False
    #: The terminal's background: ``dark``, ``light`` or ``unknown``; it chooses the column of `COLORS`.
    background = "unknown"
    keys: Optional[Keys] = None
    cursor: Dict[str, Tuple[str, int]] = {}
    #: Whether the terminal shows the menu's own screen (its alternate screen) now.
    own_screen = False
    #: Whether something was said since the menu was last shown.
    said = False
    #: What the last change wrote, shown below the menu until the next key.
    status = ""
    #: What stands in for stdout while the menu runs with the arrow keys.
    record: Optional["_Record"] = None


class _Record:
    """Stands in for stdout while the menu has the screen: it passes everything on and keeps what was said.

    What a change or a command says is shown on a cleared page of the
    menu's screen, which is gone when the menu ends.  It is kept here and
    written to the ordinary screen then.
    """

    def __init__(self, stream: Any) -> None:
        self.stream = stream
        self.kept: List[str] = []
        #: Set while a question is typed at: its line is not kept.
        self.hold = False

    def write(self, text: str) -> int:
        written = self.stream.write(text)       # first: what the stream refuses (bytes, as click tries) is not kept
        if _Mode.said and _Mode.own_screen and not self.hold:
            self.kept.append(text)
        return written

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)


def _aside(text: str) -> None:
    """Write *text* to the terminal itself, where nothing is kept: a line of keys, or a cleared screen."""
    out = _Mode.record.stream if _Mode.record is not None else sys.stdout
    out.write(text)
    out.flush()


def _own_screen(on: bool) -> None:
    """Give the menu the terminal's other screen, or give the ordinary one back and write there what was said."""
    if on != _Mode.own_screen:
        _aside("\x1b[?1049h\x1b[H\x1b[2J" if on else "\x1b[?1049l")
        _Mode.own_screen = on
        if not on and _Mode.record is not None and _Mode.record.kept:
            _aside("".join(_Mode.record.kept))
            _Mode.record.kept.clear()


def _clear() -> None:
    """A cleared page of the menu's screen, with the empty line every screen has at its top."""
    _aside("\x1b[H\x1b[2J" + ("\n" if shutil.get_terminal_size().lines >= AIRY else ""))


def _page() -> None:
    """Before something is said: on the menu's screen it gets a cleared page, as every screen of the menu has."""
    if _Mode.own_screen and not _Mode.said:
        _clear()
    _Mode.said = True


def _use_arrows(numbers: bool) -> bool:
    """Whether keys can be read one by one here: two ends of a terminal that takes cursor movement."""
    if numbers or os.environ.get("TERM", "dumb") in ("", "dumb"):
        return False
    try:
        import termios

        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        termios.tcgetattr(sys.stdin.fileno())
    except Exception:       # a stand-in for stdin, or a system without termios
        return False
    return shutil.get_terminal_size().lines >= 12


@contextlib.contextmanager
def _cbreak(fd: int) -> Iterator[None]:
    """Keys one by one and not echoed; the terminal is put back also when walls is told to end."""
    import termios
    import tty

    old = termios.tcgetattr(fd)

    def restore() -> None:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

    def ended(signum: int, _frame: Any) -> None:
        _own_screen(False)
        restore()
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    before = {s: signal.signal(s, ended) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        tty.setcbreak(fd, termios.TCSADRAIN)
        yield
    finally:
        restore()
        for s, handler in before.items():
            signal.signal(s, handler)


def _safe(text: object) -> str:
    """*text* without control characters: names in the configuration and the logs can come from a box."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def _width() -> int:
    """The width text is folded to: the terminal's, at most `WRAP_MAX`; `WRAP_DEFAULT` when it cannot be detected."""
    columns = shutil.get_terminal_size((0, 0)).columns
    return max(min(columns - 1, WRAP_MAX), 20) if columns > 0 else WRAP_DEFAULT


def _fold(text: str, width: int, hang: int = 0, whole_words: bool = False) -> List[str]:
    """*text* as lines of at most *width*, broken between words; lines that go on are set in by *hang*.

    With *whole_words* a word longer than a line is left whole (a path or
    a command to copy); without, it is broken, so that no line is longer
    than the screen is wide.
    """
    return textwrap.wrap(text, max(width, 20), subsequent_indent=" " * hang, break_on_hyphens=False,
                         break_long_words=not whole_words) or [""]


def _say(text: str = "", hang: Optional[int] = None) -> None:
    """Say *text*, folded to the width of the terminal: on a cleared page of the menu's screen, or with numbers below.

    Lines that go on are set in like the line they belong to, or by *hang*.
    A command (``$ walls ...``) is left as it is, to copy.
    """
    _page()
    width = _width()
    for line in text.split("\n"):
        if len(line) <= width or line.lstrip().startswith("$ "):
            click.echo(line)
            continue
        lead = len(line) - len(line.lstrip(" "))
        for part in _fold(line, width, lead if hang is None else hang, whole_words=True):
            click.echo(part)


def _paged(text: str) -> None:
    """Say a long *text* a screen at a time: Enter shows the next part, q leaves the rest unsaid.

    With numbers, and for a text that fits the screen, it is said at once.
    """
    width = _width()
    if _Mode.arrows:                     # set in from the edge, as every line of the menu's screen
        text = "\n".join(line if line.startswith(" ") or not line else MARGIN + line for line in text.split("\n"))
    lines = [part for line in text.split("\n")
             for part in (_fold(line, width, len(line) - len(line.lstrip(" ")), whole_words=True)
                          if len(line) > width else [line])]
    _by_screen(lines)


def _by_screen(lines: Sequence[str]) -> None:
    """Say *lines*, which are folded and may be coloured, as `_paged` does."""
    room = max(shutil.get_terminal_size().lines - 3, 5)
    _page()
    if not _Mode.arrows or _Mode.keys is None or len(lines) <= room:
        click.echo("\n".join(lines))
        return
    for at in range(0, len(lines), room):
        click.echo("\n".join(lines[at:at + room]))
        if at + room >= len(lines):
            break
        _aside(MARGIN + _paint(f"Enter: more ({len(lines) - at - room} lines)   q: enough", "keys"))
        with _cbreak(_Mode.keys.fd):
            key = ""
            while key not in ("enter", "down", "leave", "left", "end"):
                key = _Mode.keys.read()
        _aside("\r\x1b[J")
        if key != "enter" and key != "down":
            break


def _discard_typed_ahead() -> None:
    """Drop what was typed, or pasted, before a question that matters was shown."""
    if _Mode.keys is not None:
        _Mode.keys.buf = b""
    try:
        import termios

        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:       # no terminal, or not a system with termios: nothing waits there
        pass


def _invoke(args: Sequence[str]) -> bool:
    """Run ``walls ARGS`` as the command line would; say whether it went well."""
    from .cli import walls

    try:
        walls.main(args=list(args), prog_name="walls", standalone_mode=False)
    except click.ClickException as exc:
        _say("  " + exc.format_message())
        return False
    except click.Abort:
        _say("  Stopped.")
        return False
    except SystemExit as exc:
        if exc.code:
            return False
    if list(args[:1]) == ["config"] or list(args[:2]) in (["net", "allow"], ["net", "remove"]):
        _record_here()       # a permission of this folder was changed: it is a folder boxes are started in
    return True


def done(args: Sequence[str]) -> bool:
    """Run ``walls ARGS`` and say whether it went well; what it prints is said only when it did not."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        well = _invoke(args)
    if not well:
        for line in out.getvalue().rstrip("\n").split("\n") if out.getvalue().strip() else ["  It was not changed."]:
            _say(line if line.startswith(" ") or not line else MARGIN + line)
    return well


def changed(what: str, more: str = "") -> None:
    """Say that a change was written: *what*, the file it is in, and from when it counts.

    With the arrow keys it is one line below the menu, which the next key
    takes away, and it is kept for the ordinary screen after the menu.
    With numbers it is said at once.
    """
    path = str(C.config_path())
    home = os.path.expanduser("~")
    if path.startswith(home + os.sep):
        path = "~" + path[len(home):]
    text = " ".join(filter(None, [f"{what} written to {_safe(path)}.", FROM_NOW_ON, more]))
    if not _Mode.arrows:
        _say(MARGIN + text)
        return
    _Mode.status = "\n".join(filter(None, [_Mode.status, text]))
    if _Mode.record is not None:
        _Mode.record.kept.append("\n".join(_fold(MARGIN + text, _width(), len(MARGIN))) + "\n")


def shown(args: Sequence[str], title: str = "") -> None:
    """Say what ``walls ARGS`` prints, under *title*, a screen at a time."""
    _paged((MARGIN + title + "\n\n" if title else "") + captured(args).rstrip("\n"))


def captured(args: Sequence[str]) -> str:
    """What ``walls ARGS`` prints."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        _invoke(args)
    return out.getvalue()


def _paint(text: str, kind: str = "text") -> str:
    """*text* in the colour `COLORS` has for its *kind*, on the background the terminal has."""
    code = getattr(COLORS[kind], _Mode.background) if _Mode.styled else ""
    return f"\x1b[{code}m{text}\x1b[0m" if code else text


def _shade(red: float, green: float, blue: float) -> str:
    """``light`` or ``dark`` for a colour given as parts between 0 and 1, by how bright the eye finds it."""
    return "light" if 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.5 else "dark"


def _background(keys: Keys) -> str:
    """Whether the terminal's background is ``dark`` or ``light``; ``unknown`` when it cannot be found out.

    ``COLORFGBG`` says it where the terminal sets it.  Otherwise the
    terminal is asked for its background colour, and right after for what
    kind of terminal it is: every terminal answers the second, so one that
    does not know the first question is not waited for.  Keys typed
    meanwhile are kept.
    """
    import time

    last = os.environ.get("COLORFGBG", "").rpartition(";")[2]
    if last.isascii() and last.isdigit():
        return "light" if int(last) in (7, 9, 10, 11, 12, 13, 14, 15) else "dark"
    answer = re.compile(rb"\x1b\]11;rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})[^\x07\x1b]*(?:\x07|\x1b\\)")
    kind = re.compile(rb"\x1b\[\?[0-9;]*c")
    got = keys.buf
    with _cbreak(keys.fd):
        sys.stdout.write("\x1b]11;?\x07\x1b[c")
        sys.stdout.flush()
        end = time.monotonic() + BACKGROUND_WAIT
        while not kind.search(got):
            ready, _, _ = select.select([keys.fd], [], [], max(end - time.monotonic(), 0))
            data = os.read(keys.fd, 256) if ready else b""
            if not data:
                break
            got += data
    found = answer.search(got)
    keys.buf = kind.sub(b"", answer.sub(b"", got))
    if not found:
        return "unknown"
    return _shade(*(int(part, 16) / (16 ** len(part) - 1) for part in found.groups()))


#: One row as it is drawn: its pieces as ``(text, kind)``, the index of the row (None for an empty line),
#: and where its words start.  The kind is ``main`` or ``note``.
Line = Tuple[List[Tuple[str, str]], Optional[int], int]


def _body(rows: Sequence[Row], width: Optional[int] = None) -> List[Line]:
    """The rows as lines without their first column.

    Rows that do something are set apart from rows that hold state by one
    empty line.  With *width* (the arrow keys) what a row says after its
    label, its value and its note, starts in one column for all rows of
    the screen, and so do the arrows; a row that is too long for that is
    one piece, to be folded.  Where rows have values, their labels make
    the column: a row with a note alone and a longer label (a long host
    name) has its note right after the label and widens nothing.
    Without (numbers) every row is one piece.
    """
    marked = any(r.mark for r in rows)
    arrow = "\u2192" if "utf" in (getattr(sys.stdout, "encoding", "") or "").lower() else "->"
    state = [i for i, r in enumerate(rows) if r.kind != "action"]
    # with numbers a row that does something has a star; with the arrow keys the empty line above sets it apart
    left = {i: (("* " if width is None else "") if r.kind == "action" else "" if r.kind == "heading"
                else " " * r.indent + ((r.mark or "   ") + " " if marked else ""))
            for i, r in enumerate(rows)}
    hang = {i: len(text) for i, text in left.items()}
    left = {i: text + _safe(rows[i].label) for i, text in left.items()}
    value = {i: _safe(r.value) for i, r in enumerate(rows)}
    note = {i: _safe(r.note) for i, r in enumerate(rows)}
    second = [i for i in state if value[i] or note[i]]
    loose = set(range(len(rows))) if width is None else set(range(len(rows))) - set(state)
    label_end = values_end = arrows_at = 0

    def label_width(i: int) -> int:
        """How wide the label of an aligned row is drawn: to the column, or its own length when that is more."""
        return max(label_end, len(left[i]))

    def end(i: int) -> int:
        """Where the words of an aligned row end."""
        if i not in second:
            return len(left[i])
        at = label_width(i) + 3
        if value[i] and note[i]:
            return at + values_end + 3 + len(note[i])
        return at + len(value[i] or note[i])

    def own(i: int) -> int:
        """How long a row is by itself: the longest one is taken out first."""
        return len(left[i]) + len(value[i]) + len(note[i])

    for _again in range(len(rows) + 1):     # a row that does not fit is taken out, and the columns are laid again
        aligned = [i for i in second if i not in loose]
        column = [i for i in aligned if value[i]] or aligned      # the labels of rows with a value make the column
        label_end = max((len(left[i]) for i in column), default=0)
        values_end = max((len(value[i]) for i in aligned if note[i]), default=0)
        arrows_at = max((end(i) for i in state if i not in loose and rows[i].open), default=0) + 3
        over = [i for i in state if i not in loose
                and (arrows_at + len(arrow) if rows[i].open else end(i)) > (width or 0)]
        if not over:
            break
        loose.add(max(over, key=own))
    out: List[Line] = []
    before: Optional[bool] = None
    for i, r in enumerate(rows):
        apart = r.kind == "action"
        if before is not None and (apart != before or r.kind == "heading"):
            out.append(([], None, 0))
        before = apart
        if i in loose:
            said = "   ".join(filter(None, [left[i], value[i], note[i]]))
            if r.open and _Mode.arrows:
                # kept with the last word when the row is folded: spaces that do not break, put right when drawn
                said += f"   {arrow}".replace(" ", "\xa0")
            out.append(([(said, "main")], i, hang[i]))
            continue
        parts = [(left[i].ljust(label_width(i) + 3) if i in second else left[i], "main")]
        if value[i]:
            parts.append((value[i].ljust(values_end + 3) if note[i] else value[i], "main"))
        if note[i]:
            parts.append((note[i], "note"))
        if r.open:
            parts.append((" " * (arrows_at - end(i)) + arrow, "main"))
        out.append((parts, i, hang[i]))
    return out


def _bullet() -> str:
    """What begins an item of a list, as the terminal can show it."""
    return "\u2022 " if "utf" in (getattr(sys.stdout, "encoding", "") or "").lower() else "- "


def _items(lines: Sequence[str]) -> List[str]:
    """*lines* as the items of a list for the text of a question, each with a bullet; one line alone has none."""
    return [_bullet() + ln for ln in lines] if len(lines) > 1 else list(lines)


def _choose_keys(title: str, text: Sequence[str], rows: Sequence[Row], back: str, inline: bool = False,
                 popup: Optional[int] = None, now: str = "") -> Any:
    """One screen; the arrow keys move, Enter chooses.

    The menu has a screen of the terminal to itself, so only what can be
    chosen now is in sight.  What a row that does something says is on a
    cleared page of that screen, and is read until Enter before the menu
    is shown again; a row that says nothing gives the menu back at once.
    What was said is written to the ordinary screen when the menu ends.
    With *inline* the screen is drawn
    below what was just printed instead, for a question in the middle of a
    change.  With *popup* the rows are a question that stands out: between
    two lines of ``=``, long rows on several lines, and the cursor starts
    on the row of that index whatever was chosen before.  The paragraphs
    of *text* are a list, each with a bullet, when there is more than one
    (a question's text is left as it is, with the bullets of `_items`); *now*, what holds at the moment,
    stands apart below them.
    """
    assert _Mode.keys is not None
    keys = _Mode.keys
    size = shutil.get_terminal_size()
    wide = _width() - len(MARGIN)
    utf = "utf" in (sys.stdout.encoding or "").lower()
    airy = size.lines >= AIRY and not inline     # an empty line above the heading and one below it
    head = ["", _paint(title[:wide], "title")] if inline or airy else [_paint(title[:wide], "title")]
    named = len(head)                            # the lines of the heading, kept when the text is cut
    if popup is not None or airy:
        head.append("")
    bullet = _bullet() if popup is None and len(text) > 1 else ""
    for paragraph in text:
        said = bullet + _safe(paragraph)
        head += [_paint(ln) for ln in _fold(said, wide, len(_bullet()) if said.startswith(_bullet()) else 0)]
    if now:
        head += [""] if text else []
        head += [_paint(ln) for ln in _fold(_safe(now), wide)]
    if text or now or not airy:
        head.append("")
    body: List[Tuple[List[Tuple[str, str]], Optional[int]]] = []
    more: set = set()                    # lines of the body that go on from the line before
    for parts, i, hang in _body(rows, wide - 2):
        if len(parts) != 1:
            body.append((parts, i))
            continue
        for n, part in enumerate(_fold(parts[0][0], wide - 2, hang)):      # a long row goes on under its own words
            if n:
                more.add(len(body))
            body.append(([(part.replace("\xa0", " "), "main")], i))
    if popup is not None:
        rule = [("=" * wide, "rule")]
        body, more = [(rule, None), *body, (rule, None)], {n + 1 for n in more}
    can = [i for i, r in enumerate(rows) if r.chosen_by]
    cur = popup if popup is not None else can[0] if can else -1
    if popup is None and title in _Mode.cursor:      # the row that was left, by what it says: rows come and go
        label, index = _Mode.cursor[title]
        same = [i for i in can if rows[i].label == label]
        cur = same[0] if same else min(can, key=lambda i: abs(i - index)) if can else -1
    top_level = back == "Quit"

    def hint() -> str:
        row = rows[cur] if can else None
        return (("\u2191\u2193" if utf else "up/down") + " move   Enter "
                + ("choose" if row is None or row.kind not in ("check", "switch") else
                   ("untick" if row.on else "tick (asked first)") if row.kind == "check" else
                   "switch off" if row.on else "switch on (asked first)") + "   "
                + (("\u2192" if utf else "right") + f" {row.open_label or 'open'}   "
                   if row is not None and row.open else "")
                + ("q quit" if top_level else ("\u2190" if utf else "left") + " " + back.lower()))
    space = max(size.lines - len(head) - 4, 3)                       # the lines the rows have
    if popup is not None and space < len(body) < size.lines - 5:     # the question whole, before all of the text
        keep = size.lines - 3 - len(body) - 3
        head = [*head[:named], *head[named:named + max(keep - named + 1, 0)], _paint("    ...", "keys"), ""]
        space = len(body)
    drawn = 0

    def erase() -> str:
        if not inline:
            return "\x1b[H\x1b[J"
        return f"\x1b[{drawn}A\r\x1b[J" if drawn else ""

    def draw() -> None:
        nonlocal drawn
        below = [ln for part in _Mode.status.split("\n") for ln in _fold(part, wide)][:STATUS_LINES] \
            if _Mode.status and not inline else []
        room = max(space - len(below) - 1, 3) if below else space     # below the keys, so that nothing above moves
        at = next((n for n, (_t, i) in enumerate(body) if i == cur), 0)
        top = min(max(at - room // 2, 0), max(len(body) - room, 0))
        lines = list(head)
        for n, (parts, i) in enumerate(body[top:top + room], top):
            if (n == top and top > 0) or (n == top + room - 1 and n < len(body) - 1):
                lines.append(_paint("    ...", "keys"))
            elif i is None:
                lines.append("".join(_paint(said, kind) for said, kind in parts))
            else:
                main = ("cursor" if i == cur else "heading" if rows[i].kind == "heading"
                        else "row" if rows[i].chosen_by else "off")
                pieces = [["> " if i == cur and n not in more else "  ", main]]
                for said, kind in parts:             # pieces of one colour are painted as one
                    kind = main if kind == "main" or main == "off" else kind
                    if COLORS[kind] == COLORS[pieces[-1][1]]:
                        pieces[-1][0] += said
                    else:
                        pieces.append([said, kind])
                lines.append("".join(_paint(said, kind) for said, kind in pieces))
        lines += ["", *(_paint(ln, "keys") for ln in _fold(hint(), wide)[:2])]
        if below:
            lines += ["", *(_paint(ln, "status") for ln in below)]
        sys.stdout.write(erase() + "\n".join(MARGIN + ln if ln else ln for ln in lines) + "\n")
        sys.stdout.flush()
        drawn = len(lines)

    with _cbreak(keys.fd):
        if not inline:
            if _Mode.said and _Mode.own_screen:
                _aside("\n" + MARGIN + _paint("Enter: back to the menu", "keys"))
                while keys.read() not in ("enter", "end"):
                    pass
            _Mode.said = False
            _own_screen(True)
        fresh = popup is not None
        while True:
            draw()
            if fresh:
                keys.drop(POPUP_WAIT)
                fresh = False
            key = keys.read()
            _Mode.status = ""                # read: the next drawing is without it
            if key in ("up", "down") and can:
                cur = can[(can.index(cur) + (1 if key == "down" else -1)) % len(can)]
                continue
            picked: Optional[Callable[[], Any]] = None
            if key in ("leave", "end") or (key == "left" and not top_level):
                picked = lambda: BACK
            elif key == "enter" and can:
                picked = rows[cur].chosen_by
            elif key == "right" and can:
                picked = rows[cur].open
            if picked is not None:
                _Mode.cursor[title] = (rows[cur].label if can else "", cur)
                if inline:
                    sys.stdout.write(erase())
                    sys.stdout.flush()
                elif can and picked is rows[cur].act and not rows[cur].quiet:
                    _clear()       # it may ask or print: on a page of its own
                if key == "end":
                    _own_screen(False)
                    raise EOFError
                break
    return picked()


def _choose_numbers(title: str, text: Sequence[str], rows: Sequence[Row], back: str, now: str = "") -> Any:
    """One screen as a numbered list; a number and Enter chooses."""
    _say()
    _say(title)
    _say("-" * len(title))
    for line in [*text, now] if now else text:
        _say(_safe(line))
    if text or now:
        _say()
    numbered: List[Callable[[], Any]] = []
    marked = any(r.mark for r in rows)
    for parts, i, hang in _body(rows):
        said = parts[0][0] if parts else ""
        if i is None:
            _say()
            continue
        row = rows[i]
        said, hang = (said[2:], 0) if row.kind == "action" else (said, hang)
        if not row.chosen_by:
            _say(f"      {said}", hang=6 + hang)
            continue
        numbered.append(row.chosen_by)
        _say(f"  {len(numbered):>2}. {said}", hang=6 + hang)
        if row.act and row.open:
            numbered.append(row.open)
            words = (row.open_label or "open").capitalize()
            _say(f"  {len(numbered):>2}. {'    ' if marked else ''}{words}"
                 + (f" about: {_safe(row.label)}" if words == "More" else ""))
    _say(f"   0. {back}")
    while True:
        answer = click.prompt("Choose", default="", show_default=False).strip().lower()
        if answer in ("", "0", "b", "q", "back", "quit"):
            return BACK
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(numbered):
            return numbered[int(answer) - 1]()
        _say(f"  A number from 0 to {len(numbered)}.")


def choose(title: str, text: Sequence[str], rows: Sequence[Row], back: str = "Back", inline: bool = False,
           popup: Optional[int] = None, now: str = "") -> Any:
    """Show one screen and do what is chosen.

    Returns
    -------
    :
        What the chosen row returned, or `BACK`.
    """
    if _Mode.arrows:
        return _choose_keys(title, text, rows, back, inline, popup, now)
    return _choose_numbers(title, text, rows, back, now)


def loop(screen: Callable[[], Any]) -> None:
    """Show *screen* again after each choice, until it is left."""
    while screen() is not BACK:
        pass


def _raw() -> C.Config:
    from . import cli

    return cli._load_raw()


def _here() -> str:
    return os.path.realpath(os.getcwd())


def value_at(key: str, everywhere: bool = False) -> Any:
    """The value of *key* that holds for boxes of the current folder, or (*everywhere*) for all folders."""
    section, name = C.split_key(key)
    return C.effective(_raw(), None if everywhere else os.getcwd())[section][name]


def _own_list(key: str, folder: bool) -> List[str]:
    """The entries of a list that are written for all folders, or for the current folder."""
    section, name = C.split_key(key)
    table = _raw()
    if folder:
        table = table.get("folders", {}).get(C.folder_key(os.getcwd()), {})
    return [str(v) for v in table.get(section, {}).get(name, [])]


def _own(key: str) -> bool:
    """Whether the current folder has a value of its own for *key*."""
    section, name = C.split_key(key)
    return name in _raw().get("folders", {}).get(C.folder_key(os.getcwd()), {}).get(section, {})


def _asked(title: str, text: Sequence[str], yes: str, no: str) -> bool:
    """A question that stands out, on the menu's screen: *yes* or *no*, chosen with the arrow keys.

    The cursor starts on *no*, and keys typed before the question was in
    sight are dropped.
    """
    _discard_typed_ahead()
    answer = choose(title, text, [Row("action", yes, act=lambda: True, quiet=True),
                                  Row("action", no, act=lambda: False, quiet=True)], back="No", popup=1)
    return answer is True


def _github_effect(edit: Callable[[C.Config], Any]) -> Optional[List[str]]:
    """What a change of the current folder does to read-only GitHub (see `walls.ghstate`).

    Parameters
    ----------
    edit
        Makes the change in the dictionary of the config file it is given.

    Returns
    -------
    :
        None when boxes would not start afterwards: that is said, and the
        change must not be made.  Otherwise what to say in the question
        when GitHub comes into force by it, or nothing.
    """
    from . import ghstate as GS

    raw = _raw()
    try:
        found = GS.effect(raw, edit, os.getcwd())
    except C.ConfigError:
        return []                               # the command that makes the change says what is wrong
    if found.refused:
        _say("  Not changed. GitHub is on for the boxes of this folder, and a box would not start afterwards: "
             if found.before.mode == found.after.mode else
             "  Not changed. A box would not start with it: ")
        for obstacle in found.refused:
            _say(f"  - {_safe(obstacle.short)}.")
        if found.before.mode == found.after.mode:
            _say("  To make this change, turn GitHub off first (the screen GitHub).")
        return None
    if not found.brings:
        return []
    new = C.effective_after(raw, edit, os.getcwd())
    return _github_brings(new, found.after.in_force)


def _github_brings(cfg: C.Config, in_force: bool) -> List[str]:
    """What boxes can read from GitHub under *cfg*, and what that means, for a question."""
    github = cfg["github"]
    mode = github["read"]
    public = "any public repository on GitHub, without a login"
    if mode == "public":
        what = f"Boxes can then read {public}."
    else:
        listed = [_safe(e) for e in github["repos"]]
        which = (f"the repositories of the account {_safe(github['login'])}" if mode == "own" else
                 "the repositories on the list (" + (", ".join(listed) or "none yet") + ")")
        what = (f"Boxes can then read {which} on GitHub with your login, which itself never enters a box"
                + (f", and {public}" if github["public"] else "") + ".")
    text = [what]
    if mode != "public":
        text.append("The program gh can then read everything your login can read, also what is not named here.")
    text.append("Nothing can be uploaded to GitHub. Small signals can still get out: GitHub shows how often a public "
                "repository is cloned or a file downloaded, and a box chooses what it fetches. What it fetches may "
                "be code from strangers.")
    if not in_force:
        text.append("No effect yet: it counts when a box reaches only the hosts on the list (the screen Network).")
    return text


def _github_question(brings: Sequence[str]) -> bool:
    """Ask about a change by which GitHub comes into force, where the change itself takes no question."""
    text = ["GitHub is on for this folder, and comes into force by this change.", *brings]
    if _Mode.arrows:
        return _asked("Let boxes read GitHub?", [text[0], "", *_items(brings)], "Yes, let the boxes of this folder read GitHub.",
                      "No, leave it as it is")
    for line in text:
        _say("  " + line)
    return confirmed("boxes can read GitHub")


def confirmed(reason: Optional[str]) -> bool:
    """With numbers: whether a change may be written. At once when it gives nothing away, else after ``yes``."""
    if not reason:
        return True
    _say("  " + (reason if reason == S.UNKNOWN else f"This weakens the wall: {reason}") + ".")
    _discard_typed_ahead()
    answer = click.prompt("  Type yes and Enter to change it, or just Enter to cancel", default="", show_default=False)
    if answer.strip().lower() != "yes":
        _say("  Nothing was changed.")
        return False
    return True


def apply(key: str, old: Any, new: Any, args: Sequence[str], what: str = "") -> None:
    """Make one change for the current folder: ask when it weakens the wall, make it, say what was written.

    With the arrow keys a change that weakens is asked for on a screen of
    its own; with numbers it is said in full and takes the word ``yes``.
    *args* is the ``walls`` command that makes the change; it is not shown.
    """
    place = f"For boxes started in this folder ({_safe(_here())})."
    brings = _github_effect(lambda raw: _make(raw, key, new, args))
    if brings is None:
        return
    reason = S.loosens(key, old, new)
    if brings and not reason:
        reason = "boxes can read GitHub, which comes into force by this change"
    s = S.SETTINGS[key]
    change = f"{s.label} ({key}): now {_shown(old)}, afterwards {_shown(new)}."
    if _Mode.arrows:
        text = [change, *([what] if what else []), "",
                *_items([(reason if reason == S.UNKNOWN else f"This weakens the wall: {reason}") + ".",
                         *([s.help] if key != "github.read" else []), *brings]), "",
                place + " It counts from their next start."]
        if reason and not _asked("Weaken the wall of this folder?", text,
                                 "Yes, I know what this lets a box do and that it is in my best interest.",
                                 "No, leave it as it is"):
            return
    else:
        _say("  " + change)
        _say("  " + place)
        if what:
            _say("  " + what)
        for line in brings:
            _say("  " + line)
        if not confirmed(reason):
            return
    if not done(args):
        return
    if isinstance(old, list) and isinstance(new, list):
        more = [str(v) for v in new if v not in old]
        fewer = [str(v) for v in old if v not in new]
        said = " and ".join(filter(None, [f"Added {_safe(', '.join(more))} to {key}" if more else "",
                                          f"removed {_safe(', '.join(fewer))} from {key}" if fewer else ""]))
        changed(said[:1].upper() + said[1:] + ";" if said else f"New value {key} = {_shown(new)}")
    else:
        changed(f"New value {key} = {_shown(new)}")


def _make(raw: C.Config, key: str, new: Any, args: Sequence[str]) -> None:
    """Make in *raw* the change of the current folder that ``walls ARGS`` makes in the config file."""
    op, folder = args[1], os.getcwd()
    if op == "unset":
        C.unset_value(raw, key, folder)
    elif op in ("add", "remove"):
        values = C.parse_value(key, list(args[4:]))
        (C.add_values if op == "add" else C.remove_values)(raw, key, values, folder)
    else:
        C.set_value(raw, key, new, folder)


def _so_already() -> None:
    """Chosen what holds already: said with numbers; with the arrow keys the mark on the row says it."""
    if not _Mode.arrows:
        _say("  It is so already.")


def change(key: str, new_of: Callable[[Any], Any], args_of: Callable[[Any], List[str]], what: str = "") -> None:
    """Change *key* for the current folder, against the value that holds there."""
    old = value_at(key)
    new = new_of(old)
    if new == old:
        _so_already()
        return
    apply(key, old, new, args_of(new), what)


def _ask(text: str) -> str:
    """A typed answer to *text*; with the menu's screen the question is on a cleared page and is not kept."""
    if _Mode.own_screen and not _Mode.said:
        _clear()
    record = _Mode.record
    if record is not None:
        record.hold = True
    try:
        return click.prompt("  " + text, default="", show_default=False).strip()
    finally:
        if record is not None:
            record.hold = False


def _checked(key: str, value: Any) -> bool:
    """Whether *value* can be a value of *key*; the reason is said when not."""
    section, name = C.split_key(key)
    try:
        C.validate_table({section: {name: value}}, "this value")
    except C.ConfigError as exc:
        _say("  " + _safe(exc))
        return False
    return True


def _typed(prompt: str, take: Callable[[str], bool]) -> None:
    """Ask for a typed value until *take* accepts one or Enter alone is given: a refused value is asked for again."""
    while True:
        typed = _ask(f"{prompt} (Enter: cancel)")
        if not typed or take(typed):
            return


def _set_to(key: str, typed: str) -> bool:
    """Set *key* to *typed*, a value as the command line takes it; False when it cannot be a value of it."""
    try:
        new = C.parse_value(key, [typed])
    except C.ConfigError as exc:
        _say("  " + _safe(exc))
        return False
    if not _checked(key, new):
        return False
    change(key, lambda old: new, lambda new: ["config", "set", key, "--", typed])
    return True


def _set(key: str) -> None:
    _typed(f"New value for {key}", lambda typed: _set_to(key, typed))


def _add_entry(key: str, typed: str) -> bool:
    """Add *typed* to the list *key*, after the checks of the command line; False when a check refuses it."""
    from . import cli

    if not _checked(key, [typed]):
        return False
    said = ""
    if key in C.PATH_LIST_KEYS:
        path = C.os_path_value(typed)
        if not os.path.isdir(path):
            _say(f"  {_safe(path)} is not a folder that exists.")
            return False
        try:
            cli._check_setting(key, [typed])
        except click.ClickException as exc:
            _say("  " + exc.format_message())
            return False
        said = f"The folder: {_safe(path)}, {'to read and write' if key == 'mounts.rw' else 'to read only'}."
    if key == "path.parents":
        path = os.path.realpath(os.path.expanduser(typed))
        if not os.path.isdir(path):
            _say(f"  {_safe(path)} is not a folder that exists.")
            return False
        said = (f"The folder: {_safe(path)}. Everything in it can be read in a box started here, when a folder "
                "on your PATH lies in it.")
    if key == "shell.env_pass":
        said = ("Its value is handed to every box started here and to the jobs it submits; Claude can read it, "
                "and what Claude reads is sent to its service.")
        if any(word in typed.upper() for word in SECRET_WORDS):
            said = "The name looks like a login or a token. " + said
    if key in C.REPLACE_LIST_KEYS:      # a folder's list stands in place of the one for all folders
        change(key, lambda old: list(dict.fromkeys([*old, typed])),
               lambda new: ["config", "set", key, "--", *new], said)
    else:
        change(key, lambda old: [*old, typed], lambda new: ["config", "add", key, "--", typed], said)
    return True


def _add(key: str, what: str) -> None:
    """Ask for one more entry of a list and add it."""
    _typed(what, lambda typed: _add_entry(key, typed))


def _remove_entry(key: str, value: str, gone: List[str]) -> None:
    """Remove one entry of a list of the current folder; *gone* keeps it in sight, not ticked."""
    old = value_at(key)
    apply(key, old, [x for x in old if x != value], ["config", "remove", key, "--", value])
    if value not in gone:
        gone.append(value)


def _entry_rows(key: str, gone: List[str], note: str = "") -> List[Row]:
    """The entries of the list *key* as rows to tick: a tick taken away removes an entry of this folder.

    An entry that is built in or set for all folders cannot be chosen: the
    menu changes the current folder only.  One that was
    removed on this screen (*gone*) stays in sight without its tick, to put
    back.
    """
    here, everywhere = _own_list(key, True), _own_list(key, False)
    rows: List[Row] = []
    now = [str(v) for v in value_at(key)]
    for v in now:
        if v in here:
            rows.append(Row("check", v, on=True, note=note, act=lambda v=v: _remove_entry(key, v, gone)))
        elif v in everywhere:
            rows.append(Row("check", v, on=True, note="; ".join(filter(None, [note, ALL_FOLDERS]))))
        else:
            rows.append(Row("check", v, on=True, note="; ".join(filter(None, [note, "built in"]))))
    rows += [Row("check", v, on=False, note="; ".join(filter(None, [note, "removed just now"])),
                 act=lambda v=v: _add_entry(key, v)) for v in gone if v not in now]
    return rows


def _unset(key: str) -> None:
    """Take this folder's own value away, so that the one for all folders counts."""
    if not _own(key):
        _say("  This folder has no value of its own for it: it is as for all folders.")
        return
    new = value_at(key, everywhere=True)
    apply(key, value_at(key), new, ["config", "unset", key], f"Afterwards: {_shown(new)} (as for all folders).")


def setting(key: str) -> None:
    """The screen of one setting: what it is, its value as rows that show it, and the changes its kind takes."""
    gone: List[str] = []

    def screen() -> Any:
        s = S.SETTINGS[key]
        value, for_all = value_at(key), value_at(key, everywhere=True)
        text = [s.help] if s.help else []
        now = (f"Now: {_shown(value)}" + (f"    (in this folder; for all folders: {_shown(for_all)})"
                                          if value != for_all else "")
               + f"    (built in: {_shown(C.default_of(key))})")
        kind = S.kind(key)
        rows: List[Row] = []
        if kind == "bool":
            rows.append(Row("radio", "On", on=value is True, quiet=value is True, act=lambda: _set_to(key, "true")))
            rows.append(Row("radio", "Off", on=value is False, quiet=value is False,
                            act=lambda: _set_to(key, "false")))
        elif kind == "choice":
            rows += [Row("radio", word, on=value == word, quiet=value == word,
                         act=lambda word=word: _set_to(key, word))
                     for word in C.CHOICES[key]]
        elif kind == "list":
            rows += _entry_rows(key, gone)
            now = ""                     # the rows are the list, and say where each entry comes from
            what = "a variable" if key == "shell.env_pass" else "an entry"
            rows.append(action(f"Add {what}", lambda: _add(key, "Name of the variable" if key == "shell.env_pass"
                                                           else f"Entry to add to {key}")))
        else:
            rows.append(action("Change the value", lambda: _set(key)))
        if key in C.REPLACE_LIST_KEYS:
            text.append("A folder's own list stands in place of the one for all folders: adding an entry here "
                        "makes the list this folder's own.")
        if any(not r.chosen_by for r in rows):
            text.append(ALL_FOLDERS_TEXT)
        if _own(key):
            rows.append(action("Reset to the value for all folders", lambda: _unset(key)))
        return choose(TITLES.get(key, s.label), text, rows, now=now)

    loop(screen)


def _shown(value: Any) -> str:
    """A value as the menu shows it: on and off for what is switched."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return _safe(S.shown(value))


def _line(key: str, indent: int = 0) -> Row:
    """A setting as one row of a list: its label and, in the column of values, what it is now.

    Enter on a switch changes it, and the right arrow opens its page; on
    anything else both open the page.  *indent* sets a row in that is a
    part of the one above it.  With numbers a switch is a box to tick and
    a value follows its label after a colon.
    """
    s = S.SETTINGS[key]
    value = value_at(key)
    if S.kind(key) == "bool":
        return Row("switch" if _Mode.arrows else "check", s.label, on=bool(value),
                   value=_shown(value) if _Mode.arrows else "", indent=indent,
                   act=lambda: _set_to(key, "false" if value else "true"),
                   open=lambda: setting(key), open_label="more")
    if not _Mode.arrows:
        return nav(f"{s.label}: {_shown(value)}", lambda: setting(key))
    return nav(s.label, lambda: setting(key), value=_shown(value), indent=indent)


# --------------------------------------------------------------------------
# The screens written by hand
# --------------------------------------------------------------------------

def _network_now(everywhere: bool = False) -> Tuple[str, List[str]]:
    """The network of a box and its list of hosts, for the current folder or (*everywhere*) for all folders."""
    from . import presets as PR

    cfg = C.effective(_raw(), None if everywhere else os.getcwd())
    return cfg["apptainer"].get("network", "host"), PR.normal(cfg["network"]["allow"])


def _on_the_list(allow: Sequence[str]) -> str:
    """The list in a few words: its presets, and how many hosts beside them."""
    from . import presets as PR

    parts = [name if PR.state(name, allow) == "all" else f"part of {name}"
             for name in PR.offered(allow) if PR.state(name, allow) != "none"]
    other = [e for e in allow if not PR.holders(e, allow)]
    if other:
        parts.append(f"{len(other)} host(s) added by hand")
    return ", ".join(parts) if parts else "nothing yet: Claude needs the preset claude"


def _network_words(mode: str, allow: Sequence[str]) -> str:
    if mode == "host":
        return "same network as this machine"
    if mode == "none":
        return "no network"
    return "only the hosts on the list: " + _on_the_list(allow)


def _host(entry: str) -> str:
    """An entry of the list as a row shows it: without the port of https."""
    return entry[:-4] if entry.endswith(":443") else entry


def _allow(names: Sequence[str]) -> bool:
    """Allow presets or hosts, then done by ``walls net allow``.

    With the arrow keys it is asked for on a screen of its own
    (`_allow_asked`); with numbers it is said in full and takes the word.
    False when what was named is neither a preset nor a host walls takes.
    """
    from . import presets as PR

    mode, allow = _network_now()
    try:
        wanted, hosts = PR.resolve(names)
    except PR.PresetError as exc:
        _say("  " + _safe(exc))
        return False
    new = [e for name in wanted for e in PR.PRESETS[name].entries if e not in allow]
    new += [h for h in hosts if h not in allow and h not in new]
    if not new:
        _say("  On the list already.")
        return True
    if _github_effect(lambda raw: C.add_values(raw, "network.allow", new, os.getcwd())) is None:
        return True
    if _Mode.arrows:
        if _allow_asked(wanted, hosts, new, mode, allow):
            _allowed(names)
        return True
    for name in wanted:
        _say(f"  {name}: {PR.PRESETS[name].danger}")
    for host in hosts:
        _say(f"  {_safe(host)}: " + (PR.PRESETS[PR.presets_of(host)[0]].danger if PR.presets_of(host)
                                       else PR.UNKNOWN_DANGER.format(host=_safe(_host(host)))))
    _say(f"  For boxes started in this folder ({_safe(_here())}): " + _safe(", ".join(new)))
    if mode != "relay":
        _say("  (" + ("A box has the same network as this machine now" if mode == "host" else
                      "A box has no network at all now") + ", so this has no effect yet.)")
    if confirmed(S.loosens("network.allow", allow, [*allow, *new])):
        _allowed(names)
    return True


def _net_changed(said: str, word: str) -> bool:
    """Say what ``walls net allow`` or ``walls net remove`` wrote, from what it printed (*said*); False when nothing.

    *word* is how the command's own line starts: ``added to`` or
    ``removed from``.
    """
    lines = [line for line in said.splitlines() if line.startswith(word + " network.allow")]
    if not lines:
        for line in said.rstrip("\n").split("\n") if said.strip() else ["  It was not changed."]:
            _say(line if line.startswith(" ") or not line else MARGIN + line)
        return False
    hosts = ", ".join(_host(h.strip()) for h in lines[0].rpartition(": ")[2].split(","))
    mode = _network_now()[0]
    changed(f"{word.split()[0].capitalize()} {_safe(hosts)} {word.split()[1]} network.allow;",
            START_AGAIN if mode == "relay" else
            "No effect yet: a box has " + ("the same network as this machine." if mode == "host" else
                                           "no network at all."))
    return True


def _allowed(names: Sequence[str]) -> None:
    """Run ``walls net allow`` for what was agreed to, and say what it changed."""
    _net_changed(captured(["net", "allow", "--yes", "--", *names]), "added to")


def _taken_off(names: Sequence[str]) -> bool:
    """Take presets or hosts off the list of the current folder (``walls net remove``); whether it was done."""
    from . import cli
    from . import presets as PR

    allow = _network_now()[1]
    going = [e for n in names for e in (PR.removable(n, allow)[0] if n in PR.PRESETS else [n])]
    written = cli._as_written(going, os.getcwd())
    brings = _github_effect(lambda raw: C.remove_values(raw, "network.allow", written, os.getcwd()))
    if brings is None or (brings and not _github_question(brings)):
        return False
    return _net_changed(captured(["net", "remove", "--", *names]), "removed from")


def _allow_asked(wanted: Sequence[str], hosts: Sequence[str], new: Sequence[str], mode: str,
                 allow: Sequence[str]) -> bool:
    """Ask on the menu's screen whether *new* may be allowed: what it risks, then yes or no.

    Parameters
    ----------
    wanted, hosts
        The presets and the single hosts asked for, as `presets.resolve`
        gives them.
    new
        The entries that would be added.
    mode, allow
        The network of a box and the list, as they are.

    Returns
    -------
    :
        Whether "Yes" was chosen.  The cursor starts on "No", and keys
        typed before the question was in sight are dropped.
    """
    from . import presets as PR

    shown = [_safe(_host(e)) for e in new]
    one = len(shown) == 1
    text: List[str] = []
    for name in wanted:
        text += [f"'{name}' is walls' name for {PR.PRESETS[name].label}.", PR.PRESETS[name].danger, ""]
    for host in hosts:
        holders = PR.presets_of(host)
        if holders:
            preset = PR.PRESETS[holders[0]]
            text += [f"{_safe(_host(host))} is one of the hosts of '{holders[0]}' ({preset.label}).", preset.danger, ""]
        else:
            text += [PR.UNKNOWN_DANGER.format(host=_safe(_host(host))), ""]
    if not one:
        text += ["It allows: " + ", ".join(shown), ""]
    text.append(f"It counts for boxes started in this folder ({_safe(_here())}), from their next start."
                + {"host": " A box has the same network as this machine now, so the list has no effect yet.",
                   "none": " A box has no network at all now, so the list has no effect yet."}.get(mode, ""))
    what, it = (shown[0], "it") if one else (f"these {len(shown)} hosts", "them")
    _discard_typed_ahead()
    named = " and ".join(f"'{name}'" for name in wanted)
    whole = one and len(wanted) == 1 and len(PR.PRESETS[wanted[0]].entries) == 1      # a preset of one host
    title = f"Allow {named} ({shown[0]})?" if whole else f"Allow {shown[0]}?" if one else f"Allow the hosts of {named}?" if named else f"Allow {what}?"
    answer = choose(title, text, [
        Row("action", f"Yes, I know {what} and that having Claude connect to {it} is in my best interest.",
            act=lambda: True, quiet=True),
        Row("action", f"No, do not allow {what if one else it}", act=lambda: False, quiet=True),
    ], back="No", popup=1)
    return answer is True


def _allow_host() -> None:
    _typed("Host to allow for boxes started here, such as example.org", lambda typed: _allow([typed]))


def _asked_for(allow: Sequence[str]) -> Tuple[List[str], List[str]]:
    """What boxes of the current folder asked for and were refused because it is not on the list.

    Returns
    -------
    :
        ``(hosts, of_presets)``: the hosts in no preset that ``walls net
        allow`` would take (names on port 443), sorted by name, and the
        hosts of presets that were refused.  A box chose these names:
        they are shown, never acted on without the word ``yes``.
    """
    from . import presets as PR
    from . import relay as R

    hosts: List[str] = []
    of_presets: List[str] = []
    here = C.folder_key(os.getcwd())
    for e in R.read_log():
        if e.get("reason") != R.NOT_LISTED or not isinstance(e.get("target"), str) or e.get("folder") != here:
            continue
        try:
            target = R.check_entry(e["target"])
        except ValueError:
            continue
        if target in allow or target in hosts or target in of_presets or target in PR.NOT_NEEDED:
            continue
        if PR.presets_of(target):
            of_presets.append(target)
            continue
        try:
            if PR.entry_for(target) != target:
                continue
        except PR.PresetError:
            continue
        hosts.append(target)
    return sorted(hosts), of_presets


def _network_mode(word: str, then: Optional[Callable[[], Any]] = None) -> None:
    """Set what a box reaches; the kind that holds already opens what it leads to (*then*)."""
    mode, _allow_list = _network_now()
    if mode != word:
        _set_to("apptainer.network", word)
    elif then is not None:
        then()
    else:
        _so_already()


def hosts() -> None:
    """The list of hosts: presets, hosts added by hand, and hosts boxes asked for, each a box to tick."""
    from . import presets as PR

    gone: List[str] = []

    def take_off(entry: str) -> None:
        if _taken_off([entry]) and entry not in gone:
            gone.append(entry)

    def screen() -> Any:
        mode, allow = _network_now()
        for_all = _network_now(everywhere=True)[1]
        asked, asked_of_presets = _asked_for(allow)
        text = ["A box started in this folder reaches the hosts ticked here, and can also send data to them."]
        if mode == "host":
            text.append("Not in force now: a box has the same network as this machine, so it is not limited to "
                        "this list (one screen back).")
        if mode == "none":
            text.append("Not in force now: a box has no network at all (one screen back).")
        from . import ghread

        read = [_host(f"{h}:443") for h in ghread.INTERCEPTED if f"{h}:443" in allow]
        if mode == "relay" and read and ghread.in_force(C.effective(_raw(), os.getcwd())):
            text.append(f"Read-only GitHub (github.read) is on. It decides what boxes read from {', '.join(read)}, "
                        "ticked here or not.")
        rows: List[Row] = []
        width = max(len(n) for n in PR.PRESETS) + 2
        if any(e in PR.PRESETS["github"].entries for e in asked_of_presets) and not read:
            text.append("A box asked for GitHub. To let boxes read from it, use the screen GitHub, not this list.")
        for name in PR.offered(allow):
            preset = PR.PRESETS[name]
            state = PR.state(name, allow)
            held = [e for e in preset.entries if e in allow]
            note = (f"{len(held)} of its {len(preset.entries)} hosts allowed; this row allows the rest"
                    if state == "some" else
                    "a box asked for it" if state == "none" and any(e in asked_of_presets for e in preset.entries)
                    else "")
            rows.append(Row("check", name if _Mode.arrows else f"{name:<{width}}{preset.label}",
                            value=preset.label if _Mode.arrows else "",
                            on={"all": True, "some": None}.get(state, False),
                            note=ALL_FOLDERS if all(e in for_all for e in preset.entries) else note,
                            quiet=state != "all",
                            act=None if all(e in for_all for e in preset.entries)
                            else (lambda name=name: _taken_off([name])) if state == "all"
                            else (lambda name=name: _allow([name]))))
            if state != "some":
                continue
            for entry in preset.entries:     # allowed in part: which hosts, each with a box of its own
                if entry in for_all:
                    rows.append(Row("check", _host(entry), on=True, indent=4, note=ALL_FOLDERS))
                elif entry in held:
                    rows.append(Row("check", _host(entry), on=True, indent=4,
                                    act=lambda entry=entry: _taken_off([entry])))
                else:
                    rows.append(Row("check", _host(entry), on=False, indent=4, quiet=True,
                                    note="a box asked for it" if entry in asked_of_presets else "",
                                    act=lambda entry=entry: _allow([entry])))
        for entry in allow:
            if not PR.holders(entry, allow) and entry in for_all:
                rows.append(Row("check", _host(entry), on=True, note="added by hand; " + ALL_FOLDERS))
            elif not PR.holders(entry, allow):
                rows.append(Row("check", _host(entry), on=True, note="added by hand",
                                act=lambda entry=entry: take_off(entry)))
        for entry in gone:
            if entry not in allow and not PR.holders(entry, allow):
                rows.append(Row("check", _host(entry), on=False, note="removed just now", quiet=True,
                                act=lambda entry=entry: _allow([entry])))
        new = [entry for entry in asked if entry not in gone]
        if new:                              # a list of its own below the others: once ticked, a host is in the one above
            rows.append(Row("heading", ASKED_HEADING))
        for entry in new[:ASKED_MAX]:
            rows.append(Row("check", _host(entry), on=False, quiet=True, act=lambda entry=entry: _allow([entry])))
        if new:
            text.append("Hosts a box of this folder asked for that walls does not know are in a list of their own, "
                        "below the others. Claude can be misled by text it reads "
                        "(a web page, a README, a package): before you tick one, check that you know the site, "
                        "that it is spelled right and why the work needs it.")
        if len(new) > ASKED_MAX:
            text.append(f"{len(new) - ASKED_MAX} more hosts were asked for: walls net log --here --summary")
        if any(not r.chosen_by for r in rows):
            text.append(ALL_FOLDERS_TEXT)
        rows += [action("Add another host", _allow_host),
                 action("Show the list in full", lambda: shown(["net", "list"]))]
        return choose("Hosts on the list", text, rows)

    loop(screen)


def network() -> None:
    """The network screen: what a box reaches, as one of three."""
    def screen() -> Any:
        mode, allow = _network_now()
        text = ["What a box reaches. It can also send data to every host it reaches. With only the hosts on "
                "the list, a job the box submits to Slurm has no network."]
        return choose("Network", text, [
            Row("radio", "Same network as this machine", on=mode == "host", quiet=mode == "host",
                act=lambda: _network_mode("host")),
            Row("radio", "No network", on=mode == "none", quiet=mode == "none", act=lambda: _network_mode("none")),
            Row("radio", "Only the hosts on the list", on=mode == "relay", note=f"({_on_the_list(allow)})",
                act=lambda: _network_mode("relay", hosts), open=hosts, open_label="edit the list"),
        ])

    loop(screen)


#: The page that says how to put right what keeps GitHub from being turned on.
GITHUB_PAGE = "https://munch-group.org/walls/pages/overview.html#when-github-cannot-be-turned-on"

#: The modes of ``github.read``, as the menu names them.
GITHUB_MODES = {"public": "Public repositories, no login", "own": "Repositories under your own account",
                "list": "Only the repositories listed"}

#: The screen on which a setting that is in the way of GitHub is changed.
_CHANGED_ON = {"apptainer.network": "Network", "network.allow": "Network, then the list of hosts",
               "shell.env_pass": "Variables", "mounts.ro": "Folders", "mounts.rw": "Folders",
               "path.mount_host_path": "Folders", "paths.own_home": "Box home"}


def _changed_where(obstacle: Any) -> str:
    """Where what is in the way of GitHub can be changed: a screen of the menu, or the page that has the commands."""
    screen = _CHANGED_ON.get(obstacle.key)
    if screen and obstacle.key in ("network.allow", "shell.env_pass", "mounts.ro", "mounts.rw"):
        own = _own_list(obstacle.key, True)
        if obstacle.key == "network.allow":
            from . import presets as PR

            own += PR.normal(own)
        if any(e not in own for e in obstacle.entries):
            return f"It is set for all folders and cannot be changed here: see {GITHUB_PAGE}"
    return f"Change it on the screen {screen}." if screen else f"It cannot be changed here: see {GITHUB_PAGE}"


def _github_words() -> str:
    """What boxes of the current folder read from GitHub, for the first screen."""
    from . import ghstate as GS

    cfg = C.effective(_raw(), os.getcwd())
    now = GS.look(cfg, os.getcwd())
    github = cfg["github"]
    if now.mode == "off":
        return "off"
    if now.obstacles:
        return "on, but a box does not start"
    if not now.in_force:
        return "public repositories, not in force with this network"
    if now.mode == "public":
        return "public repositories"
    repos = [_safe(e) for e in github["repos"]]
    which = ("your own repositories" if now.mode == "own" else
             "no repository listed" if not repos else
             ", ".join(repos[:2]) + (f" and {len(repos) - 2} more" if len(repos) > 2 else ""))
    return which + (", and public ones" if github["public"] else "")


def _github_list(new: List[str], what: str = "") -> None:
    """Write *new* as this folder's own list of repositories."""
    key = "github.repos"
    if not _own(key) and value_at(key):
        what = " ".join(filter(None, [what, "This folder gets a list of its own by it: a later change of the list "
                                            "for all folders no longer counts here."]))
    apply(key, value_at(key), new, ["config", "set", key, *(["--", *new] if new else ["--empty"])], what)


def github_repos() -> None:
    """The repositories boxes of this folder read, each a box to tick."""
    key = "github.repos"
    gone: List[str] = []

    def add(entry: str) -> bool:
        if not _checked(key, [entry]):
            return False
        now = value_at(key)
        if entry in now:
            _say("  On the list already.")
        else:
            _github_list([*now, entry])
        return True

    def take_off(entry: str) -> None:
        _github_list([e for e in value_at(key) if e != entry])
        if entry not in gone:
            gone.append(entry)

    def screen() -> Any:
        now, for_all = value_at(key), value_at(key, everywhere=True)
        text = ["Each entry is owner/name, or owner/* for everything of an account or organization."]
        if _own(key):
            text.append("This folder has a list of its own, in place of the one for all folders.")
        elif for_all:
            text.append("This is the list for all folders. A change here makes a list of its own for this folder, "
                        "and a later change of the list for all folders no longer counts here.")
        if value_at("github.read") != "list":
            text.append("Not in force now: it counts with 'Only the repositories listed' (one screen back).")
        rows = [Row("check", _safe(e), on=True, note="" if _own(key) else ALL_FOLDERS, act=lambda e=e: take_off(e))
                for e in now]
        rows += [Row("check", _safe(e), on=False, note="removed just now" if e in gone else "on the list for all folders",
                     act=lambda e=e: add(e)) for e in dict.fromkeys([*for_all, *gone]) if e not in now]
        if not now:
            rows.insert(0, Row("text", "none: no repository is read with your login by git"))
        rows.append(action("Add a repository", lambda: _typed("Repository to add, as owner/name or owner/*", add)))
        if _own(key):
            rows.append(action("Reset to the value for all folders", lambda: _unset(key)))
        return choose("Repositories on the list", text, rows)

    loop(screen)


def github() -> None:
    """The GitHub screen: what boxes read from GitHub, as one of four, and what is in the way."""
    from . import ghstate as GS

    key = "github.read"

    def screen() -> Any:
        cfg = C.effective(_raw(), os.getcwd())
        now = cfg["github"]["read"]
        states = {mode: GS.look(cfg, os.getcwd(), mode) for mode in GS.MODES}
        text = ["What Claude can read from GitHub: clone, fetch and download. Nothing can be written to GitHub from a "
                "box, whatever is chosen here."]
        if now != "off" and states[now].obstacles:
            text.append("A box does not start now, for what is said below.")
        elif now != "off" and not states[now].in_force:
            text.append("Not in force now: it counts when a box reaches only the hosts on the list (the screen "
                        "Network).")
        in_the_way: Dict[str, List[str]] = {}
        for mode, state in states.items():
            for obstacle in state.obstacles:
                line = f"{_safe(obstacle.short)}. {_safe(_changed_where(obstacle))}"
                in_the_way.setdefault(line, []).append(mode)
        for line, modes in in_the_way.items():
            which = ("all three" if len(modes) == len(GS.MODES) else "the two with your login"
                     if modes == ["own", "list"] else " and ".join(f"'{GITHUB_MODES[m]}'" for m in modes))
            text.append(f"In the way of {which}: {line}")
        text.append("Whether your login works, and whether this machine can start such a box, is found out when a "
                    "box starts.")

        def choice(mode: str, value: str = "") -> Row:
            blocked = bool(states[mode].obstacles) and mode != now
            act = _so_already if mode == now else lambda: _set_to(key, mode)
            return Row("radio", GITHUB_MODES[mode], on=mode == now, value=value, quiet=mode == now,
                       act=None if blocked else act,
                       note="cannot be chosen now: see above" if blocked else "")

        repos = cfg["github"]["repos"]
        rows = [Row("radio", "Off", on=now == "off", quiet=now == "off",
                    act=_so_already if now == "off" else lambda: _set_to(key, "off")),
                choice("public"), choice("own", _safe(cfg["github"]["login"])), choice("list")]
        rows.append(nav("The list of repositories", github_repos,
                        value=f"{len(repos)} on it" if repos else "none"))
        if now in ("own", "list"):
            rows.append(_line("github.public"))
        if _own(key):
            rows.append(action("Reset to the value for all folders", lambda: _unset(key)))
        return choose("GitHub", text, rows)

    loop(screen)


def folders() -> None:
    """The folders screen: what a box reads and writes beside the walled folder."""
    gone_ro: List[str] = []
    gone_rw: List[str] = []

    def screen() -> Any:
        cfg = C.effective(_raw(), os.getcwd())
        text = [f"A box started here can change everything in {_safe(_here())}. Outside that folder it can read "
                "or change only what is ticked here."]
        if cfg["path"]["mount_host_path"]:
            around = ", ".join(_safe(p) for p in cfg["path"]["parents"])
            text.append("With the programs of this machine ticked, a box can read the folders on your PATH"
                        + (f", and everything in: {around}" if around else "") + ".")
        entries = [*_entry_rows("mounts.ro", gone_ro, "read only"),
                   *_entry_rows("mounts.rw", gone_rw, "read and write")]
        if any(not r.chosen_by for r in entries):
            text.append(ALL_FOLDERS_TEXT)
        return choose("Folders", text, [
            _line("path.mount_host_path"),
            _line("path.parents", indent=2),
            *entries,
            action("Add a folder a box can read", lambda: _add("mounts.ro", "Folder a box can read, as a path")),
            action("Add a folder a box can write", lambda: _add("mounts.rw", "Folder a box can write, as a path")),
        ])

    loop(screen)


def slurm() -> None:
    """The Slurm screen: on or off, and the limits, in the order of the table."""
    keys = [k for k, s in S.SETTINGS.items() if s.group == "slurm" and s.menu]

    def screen() -> Any:
        text = ["With Slurm jobs on, Claude can submit batch jobs from a box, within these limits. "
                "Each job runs in a box of its own on the same folder. 'walls doctor' says whether "
                "Slurm works for boxes started here."]
        caps = C.user_caps(_raw())
        text.append(f"The boxes of all your folders together: at most {caps['user_max_jobs'][0]} jobs at once and "
                    f"{caps['user_max_submissions_per_day'][0]} submissions a day. Unless those are set, they "
                    "follow the largest limit any folder has: a higher limit here raises them.")
        return choose("Slurm jobs", text, [_line(keys[0]), *(_line(key, indent=2) for key in keys[1:]),
                                           _line("slurm.allow_shared_pid")])

    loop(screen)


def allowed_now() -> None:
    """What a box started in the current folder would be told it may do."""
    out = captured(["run", "--dry-run"])
    start = out.find("This is a walls box.")
    told = out[start if start >= 0 else 0:].split("# command:")[0].rstrip()
    if start < 0:
        _paged("\n".join(["", "", "", told if told else "  walls could not work out a box for this folder."]))
        return
    _by_screen([_margin() + _paint("What Claude is told in a box started here", "title"), "", *_told(told)])


def _margin() -> str:
    """What a line of a long text is set in by."""
    return MARGIN if _Mode.arrows else ""


def _prose(text: str, item: bool = False) -> List[str]:
    """A paragraph, or an *item* of a list with a bullet, as lines for the screen, the commands in it coloured."""
    from . import info as I

    def coloured(line: str) -> str:
        at, parts = 0, []
        for m in I.COMMAND.finditer(line):
            parts += [_paint(line[at:m.start()]), _paint(m[0], "data")]
            at = m.end()
        return "".join([*parts, _paint(line[at:])])

    begin, rest = (_bullet(), " " * len(_bullet())) if item else ("", "")
    return [coloured(ln) for ln in I.folded(text, _width(), _margin() + begin, _margin() + rest)]


def _entry(text: str) -> List[str]:
    """An entry of a list, or a command, and words about it after two spaces, as lines for the screen."""
    out = []
    for n, part in enumerate(_fold(text, _width() - len(_margin()) - 4, 4, whole_words=True)):
        m = None if n else re.match(r'("(?:[^"\\]|\\.)*"|\S.*?)(  .*)?\Z', part)
        name, words = (m[1], m[2] or "") if m else ("", part)
        kinds = ("note", "data") if name.endswith(":") else ("data", "note")          # a label, or the thing itself
        out.append(_margin() + "    " + "".join(_paint(t, k) for t, k in zip((name, words), kinds) if t))
    return out


def _told(text: str) -> List[str]:
    """The text of `walls.info.render` as lines for the screen: folded to its width, with bullets and colours."""
    from . import info as I

    out: List[str] = []
    prose: List[str] = []                    # the lines of the paragraph or item that is being read

    def end() -> None:
        """Fold what was read of a paragraph or an item anew."""
        if prose:
            said = " ".join(ln.strip() for ln in prose)
            item = said.startswith("- ")
            out.extend(_prose(said[2:] if item else said, item))
            prose.clear()

    for line in text.split("\n"):
        if not line or line in I.HEADINGS or line.startswith("    ") or line.startswith("- "):
            end()
        if line.startswith("    "):
            out.extend(_entry(line.strip()))
        elif line in I.HEADINGS:
            out.append(_margin() + _paint(line, "title"))
        elif line:
            prose.append(line)
        else:
            out.append("")
    end()
    return out


#: A folder every walls box has: where it is, the menu does not run.  The tests name another, to run in a box too.
BOX_INFO = "/walls/info"

#: At most this many refused Slurm requests are shown, the latest.
REQUESTS_MAX = 30


def refused() -> None:
    """What boxes asked for and did not get: hosts, and Slurm requests."""
    def heading(text: str) -> List[str]:
        return [*(_margin() + _paint(ln, "title") for ln in _fold(text, _width() - len(_margin()))), ""]

    _by_screen([*heading("Hosts that boxes of this folder asked for:"), *_refused_hosts(), "",
                *heading("Slurm requests of boxes that were refused:"), *_refused_requests()])


def _refused_hosts() -> List[str]:
    """The hosts boxes of the current folder were refused: what to do about them, then the hosts by what walls knows."""
    from . import ghread as G
    from . import relay as R
    from .cli import refused_hosts

    here = C.folder_key(os.getcwd())
    cfg = C.effective(_raw(), os.getcwd())
    read_only, hosts = refused_hosts([e for e in R.read_log() if e.get("folder") == here], cfg["network"]["allow"],
                                     G.in_force(cfg))
    if not hosts and not read_only:
        return _prose("None.")
    out: List[str] = []
    unknown = any(h.unknown for h in hosts)
    if unknown or any(h.preset for h in hosts):
        out += _prose("Claude can be misled by text it reads (a web page, a README, a package). Before you allow a "
                      "host, check that you know the site and why the work needs it.", item=True)
        out += _prose("To allow one: the screen Network, then the list of hosts. Those a box asked for are there to "
                      "tick.", item=True)
    if unknown:
        out += _prose("A site often uses several hosts: expect to allow, start Claude again and look here two or "
                      "three times.", item=True)
        out += _prose("R packages need no new host: they install with conda (r-NAME, bioconductor-NAME).", item=True)
    if any(h.github for h in hosts):
        out += _prose("To let boxes read from GitHub: the screen GitHub. No host has to be allowed for it.", item=True)
    if read_only:
        out += _prose(f"Read-only GitHub refused {read_only} request(s). 'walls net log --here' shows them with path "
                      "and reason, in a terminal outside the menu.", item=True)
    groups: Dict[str, List[str]] = {}        # those that can be allowed first, then those walls does not know
    for h in sorted(hosts, key=lambda h: (0 if h.preset else 1 if h.unknown else 2)):
        groups.setdefault(h.said, []).append(_host(h.target))
    for said, names in groups.items():
        out += ["", *_prose(said[:1].upper() + said[1:] if not said.startswith("gh's") else said)]
        for name in names:
            out += _entry(_safe(name))
    return out[1:] if out[:1] == [""] else out


def _refused_requests() -> List[str]:
    """The Slurm requests that were refused or failed, the latest first, each with the reason."""
    from .cli import slurm_command, slurm_requests

    entries = slurm_requests(refused=True)
    if not entries:
        return _prose("None.")
    more = len(entries) > REQUESTS_MAX
    out = _prose("From the boxes of all your folders, the latest first"
                 + (f"; the latest {REQUESTS_MAX} of {len(entries)}." if more else "."))
    for e in reversed(entries[-REQUESTS_MAX:]):
        out += ["", _margin() + _paint(_safe(e.get("time", "")).replace("T", " "), "note")]
        out += [_margin() + _paint(ln, "data") for ln in _fold(slurm_command(e), _width() - len(_margin()), 4, True)]
        for part in str(e.get("message") or "").strip().splitlines():
            out += [_margin() + "    " + _paint(ln) for ln in _fold(_safe(part), _width() - len(_margin()) - 4, 0, True)]
    return out


def _no_box_here() -> Optional[str]:
    """Why walls starts no box in the current folder (the home folder, ``/``, one of walls' own), or None."""
    from pathlib import Path

    from . import launch as L

    cfg = C.effective(_raw(), os.getcwd())
    home = Path(os.path.realpath(os.environ.get("HOME") or os.path.expanduser("~")))
    try:
        L.check_writable(Path(_here()), cfg, home, "walled folder")
        return L.mount_problem(os.getcwd(), cfg)
    except L.LaunchError as exc:
        return str(exc)


def _record_here() -> None:
    """Put the current folder on the record of walled folders, as the start of a box in it would.

    Done when the menu first changes a permission of the folder, not when
    it is opened: looking changes nothing.
    """
    from . import walled as W

    try:
        W.add(_here(), "folder", again=True)
    except OSError as exc:
        _say(f"  (This folder could not be recorded as walled: {_safe(exc)})")


def main(numbers: bool = False) -> None:
    """The first level, until it is left.

    Parameters
    ----------
    numbers
        Numbered questions also at a terminal.
    """
    from . import cli

    if os.environ.get("WALLS_BOX") or os.path.isdir(BOX_INFO):
        raise click.ClickException("this is a walls box. Settings are changed outside the box: run "
                                   "'walls permissions' in a terminal there.")
    cli._net_state()          # the installation check of a box start: a box must not have changed what runs here
    why = _no_box_here()
    if why:
        raise click.ClickException("walls starts no box in this folder, so there are no permissions to set "
                                   f"here: {why}")
    _Mode.arrows = _use_arrows(numbers)
    _Mode.styled = _Mode.arrows and not os.environ.get("NO_COLOR")
    _Mode.keys = Keys(sys.stdin.fileno()) if _Mode.arrows else None
    _Mode.background = _background(_Mode.keys) if _Mode.styled and _Mode.keys is not None else "unknown"
    _Mode.cursor = {}

    def first(label: str, value: str, open: Callable[[], Any]) -> Row:
        return held(label, value, open, between=" " * (13 - len(label)))

    def screen() -> Any:
        mode, allow = _network_now()
        cfg = C.effective(_raw(), os.getcwd())
        more = len(cfg["mounts"]["ro"]) + len(cfg["mounts"]["rw"])
        passed = cfg["shell"]["env_pass"]
        title = f"Permissions for box in {_safe(os.path.basename(_here()) or _here())}"
        return choose(title, [], [
            first("Network", _network_words(mode, allow), network),
            first("GitHub", _github_words(), github),
            first("Folders", f"the folder a box is started in, and {more} more", folders),
            first("Slurm jobs", "on" if cfg["slurm"]["enabled"] else "off", slurm),
            first("Variables", (f"{len(passed)} of your shell's variables are handed to a box" if passed
                                else "none of your shell's variables is handed to a box"),
                  lambda: setting("shell.env_pass")),
            first("Box home", ("this folder's own" if cfg["paths"]["own_home"]
                               else "shared with the boxes of your other folders"),
                  lambda: setting("paths.own_home")),
            first("Keyring", ("a box may share the session keyring of your shell"
                              if cfg["launch"]["allow_shared_keyring"] else "a box never shares yours"),
                  lambda: setting("launch.allow_shared_keyring")),
            action("Show what a box started here is allowed", allowed_now),
            action("Show what was refused", refused),
        ], back="Quit")

    _Mode.own_screen = _Mode.said = False
    _Mode.status = ""
    before = sys.stdout
    if _Mode.arrows:
        _Mode.record = sys.stdout = _Record(before)      # what is said on the menu's screen, for the ordinary one
    try:
        loop(screen)
    except (click.Abort, EOFError, KeyboardInterrupt):
        _own_screen(False)
        _say()
    finally:
        _own_screen(False)
        sys.stdout, _Mode.record = before, None
