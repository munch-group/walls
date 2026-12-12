"""``walls menu``: the common settings, asked for with numbered questions.

Every screen is a title, a few lines of text and a numbered list; a number
and Enter chooses, Enter alone goes back.  There is no raw terminal mode
and no key decoding, so it is the same in tmux, through ``srun --pty`` and
over a slow line.

The menu holds no rule of its own.  Every change is made by running the
``walls`` command that does it, which is shown first: validation, scope
and the questions of ``walls net allow`` are the ones of the command
line, and what the menu did can be typed again or put in a script.  What
a change gives away comes from the table of settings (`walls.settings`);
a change that weakens the wall is shown in full (the command, what it
names and for which folders) and written only after the word ``yes`` was
typed.  The numbers of a screen do not move when its state changes, so a
number typed ahead means what it meant.
"""

from __future__ import annotations

import contextlib
import io
import os
import shlex
import sys
from typing import Any, Callable, List, Optional, Sequence, Tuple

import click

from . import config as C
from . import settings as S

#: One line of a screen: what it says, and what choosing it does (None: a
#: line that cannot be chosen).
Option = Tuple[str, Optional[Callable[[], Any]]]

#: Returned by an action to leave the screen it was chosen on.
BACK = object()

#: Said after a change of a setting.
FROM_NOW_ON = "  This applies to boxes started from now on."


def _safe(text: object) -> str:
    """*text* without control characters: names in the configuration and the logs can come from a box."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def _say(text: str = "") -> None:
    click.echo(text)


def _discard_typed_ahead() -> None:
    """Drop what was typed, or pasted, before a question that matters was shown."""
    try:
        import termios

        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:       # no terminal, or not a system with termios: nothing waits there
        pass


def run(args: Sequence[str], quiet: bool = False) -> bool:
    """Run ``walls ARGS`` as the command line would, after showing it; say whether it went well."""
    from .cli import walls

    if not quiet:
        _say("  $ walls " + " ".join(shlex.quote(a) for a in args))
    try:
        walls.main(args=list(args), prog_name="walls", standalone_mode=False)
    except click.ClickException as exc:
        _say("  " + exc.format_message())
        return False
    except click.Abort:
        _say("  Stopped.")
        return False
    except SystemExit as exc:
        return not exc.code
    return True


def captured(args: Sequence[str]) -> str:
    """What ``walls ARGS`` prints."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        run(args, quiet=True)
    return out.getvalue()


def choose(title: str, text: Sequence[str], options: Sequence[Option], back: str = "Back") -> Any:
    """Show one screen and do what is chosen; 0 (or Enter alone, b, q) goes back.

    Returns
    -------
    :
        What the chosen action returned, or `BACK`.
    """
    _say()
    _say(title)
    _say("-" * len(title))
    for line in text:
        _say(line)
    if text:
        _say()
    numbered = [(label, action) for label, action in options if action is not None]
    n = 0
    for label, action in options:
        if action is None:
            _say(f"      {label}")
        else:
            n += 1
            _say(f"  {n:>2}. {label}")
    _say(f"   0. {back}")
    while True:
        answer = click.prompt("Choose", default="", show_default=False).strip().lower()
        if answer in ("", "0", "b", "q", "back", "quit"):
            return BACK
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(numbered):
            return numbered[int(answer) - 1][1]()
        _say(f"  A number from 0 to {len(numbered)}.")


def loop(screen: Callable[[], Any]) -> None:
    """Show *screen* again after each choice, until it is left."""
    while screen() is not BACK:
        pass


def _raw() -> C.Config:
    from . import cli

    return cli._load_raw()


def _here() -> str:
    return os.path.realpath(os.getcwd())


def _walled_here() -> bool:
    """Whether the current folder is one that boxes have been started in."""
    from . import walled as W

    return any(e.path == _here() and e.kind == "folder" for e in W.entries())


def _for_all(where: Sequence[str]) -> bool:
    return "--global" in where


def value_at(key: str, where: Optional[Sequence[str]] = None) -> Any:
    """The value of *key* that holds for all folders (*where* says ``--global``) or for the current one."""
    section, name = C.split_key(key)
    folder = None if where is not None and _for_all(where) else os.getcwd()
    return C.effective(_raw(), folder)[section][name]


def _own_list(key: str, folder: bool) -> List[str]:
    """The entries of a list that are written for all folders, or for the current folder."""
    section, name = C.split_key(key)
    table = _raw()
    if folder:
        table = table.get("folders", {}).get(C.folder_key(os.getcwd()), {})
    return [str(v) for v in table.get(section, {}).get(name, [])]


def scope(key: str) -> Optional[List[str]]:
    """The arguments that say where a change of *key* counts, asked for when there is a choice.

    A setting that counts for all folders only, and a change made from a
    folder that is not walled, is for all folders.  None: the question was
    left without an answer.
    """
    if S.global_only(key) or not _walled_here():
        return ["--global"]
    picked = choose("Where should it count?", [], [
        (f"This folder only ({_safe(_here())})", lambda: []),
        ("All folders", lambda: ["--global"]),
    ], back="Do not change it")
    return None if picked is BACK else picked


def confirmed(reason: Optional[str]) -> bool:
    """Whether a change may be written: at once when it gives nothing away, else after the word ``yes``."""
    if not reason:
        return True
    _say("  " + (reason if reason == S.UNKNOWN else f"This weakens the wall: {reason}") + ".")
    _discard_typed_ahead()
    answer = click.prompt("  Type yes to change it", default="", show_default=False)
    if answer.strip().lower() != "yes":
        _say("  Nothing was changed.")
        return False
    return True


def apply(key: str, where: Sequence[str], old: Any, new: Any, args: Sequence[str], what: str = "") -> None:
    """Make one change: show the command, what it names and for whom; ask when it weakens; run it."""
    _say("  $ walls " + " ".join(shlex.quote(a) for a in args))
    _say("  " + ("For boxes of all folders." if _for_all(where) else
                 f"For boxes of this folder only ({_safe(_here())})."))
    if what:
        _say("  " + what)
    if confirmed(S.loosens(key, old, new)) and run(args, quiet=True):
        _say(FROM_NOW_ON)


def change(key: str, new_of: Callable[[Any], Any], args_of: Callable[[List[str], Any], List[str]],
           what: str = "") -> None:
    """Ask where a change of *key* counts, then make it against the value that holds there."""
    where = scope(key)
    if where is None:
        return
    old = value_at(key, where)
    new = new_of(old)
    apply(key, where, old, new, args_of(where, new), what)


def _ask(text: str) -> str:
    return click.prompt("  " + text, default="", show_default=False).strip()


def _checked(key: str, value: Any) -> bool:
    """Whether *value* can be a value of *key*; the reason is said when not."""
    section, name = C.split_key(key)
    try:
        C.validate_table({section: {name: value}}, "this value")
    except C.ConfigError as exc:
        _say("  " + _safe(exc))
        return False
    return True


def _set_to(key: str, typed: str) -> None:
    """Set *key* to *typed*, a value as the command line takes it."""
    try:
        new = C.parse_value(key, [typed])
    except C.ConfigError as exc:
        _say("  " + _safe(exc))
        return
    if _checked(key, new):
        change(key, lambda old: new, lambda where, new: ["config", "set", *where, key, "--", typed])


def _set(key: str) -> None:
    typed = _ask(f"New value for {key} (Enter: leave it)")
    if typed:
        _set_to(key, typed)


def _add(key: str, what: str) -> None:
    """Ask for one more entry of a list and add it."""
    from . import cli

    typed = _ask(f"{what} (Enter: none)")
    if not typed or not _checked(key, [typed]):
        return
    said = ""
    if key in C.PATH_LIST_KEYS:
        path = C.os_path_value(typed)
        if not os.path.isdir(path):
            _say(f"  {_safe(path)} is not a folder that exists.")
            return
        try:
            cli._check_setting(key, [typed])
        except click.ClickException as exc:
            _say("  " + exc.format_message())
            return
        said = f"The folder: {_safe(path)}, {'to read and write' if key == 'mounts.rw' else 'to read only'}."
    if key in C.REPLACE_LIST_KEYS:      # a folder's list stands in place of the one for all folders
        change(key, lambda old: list(dict.fromkeys([*old, typed])),
               lambda where, new: ["config", "set", *where, key, "--", *new], said)
    else:
        change(key, lambda old: [*old, typed], lambda where, new: ["config", "add", *where, key, "--", typed], said)


def _remove(key: str) -> None:
    """Remove one entry of a list, from where it is written."""
    here, everywhere = _own_list(key, True), _own_list(key, False)
    options: List[Option] = []
    for v in value_at(key):
        levels = [w for w, own in (([], here), (["--global"], everywhere)) if v in own]
        if not levels:
            options.append((f"{_safe(v)}   (built in: stays)", None))
        for where in levels:
            options.append((f"{_safe(v)}   ({'for all folders' if _for_all(where) else 'for this folder'})",
                            (lambda v=v, where=where: (v, where))))
    if not any(action for _label, action in options):
        for label, _action in options:
            _say("  " + label)
        _say("  Nothing here can be removed.")
        return
    picked = choose(f"Remove from {key}", [], options, back="Remove nothing")
    if picked is BACK:
        return
    v, where = picked
    old = value_at(key, where)
    apply(key, where, old, [x for x in old if x != v], ["config", "remove", *where, key, "--", v])


def _unset(key: str) -> None:
    """Take a value away, so that the one behind it counts: the default, or the one for all folders."""
    where = scope(key)
    if where is None:
        return
    old = value_at(key, where)
    new = C.default_of(key) if _for_all(where) else value_at(key, ["--global"])
    apply(key, where, old, new, ["config", "unset", *where, key],
          f"Afterwards: {_shown(new)}" + ("" if _for_all(where) else " (as for all folders)") + ".")


def setting(key: str) -> None:
    """The screen of one setting: what it is, its value, and the changes its kind takes."""
    def screen() -> Any:
        s = S.SETTINGS[key]
        value, for_all = value_at(key), value_at(key, ["--global"])
        text = [s.help] if s.help else []
        text.append(f"Now: {_shown(value)}" + (f"    (in this folder; for all folders: {_shown(for_all)})"
                                               if value != for_all else "")
                    + f"    (built in: {_shown(C.default_of(key))})")
        text.append("For all folders only." if S.global_only(key) else
                    "Can differ per folder; you are asked where a change counts." if _walled_here() else
                    "A change here counts for all folders (no box was started in this folder yet).")
        if not s.menu:
            text += ["Not changed in the menu: it switches a check of walls off, or says where walls keeps "
                     "its own files.", f"The command:  walls config set {key} VALUE"
                     + (" --global" if S.global_only(key) else "")]
            return choose(f"{s.label}  ({key})", text, [])
        kind = S.kind(key)
        options: List[Option] = []
        if kind == "bool":
            options.append(("Turn it on", lambda: _set_to(key, "true")))
            options.append(("Turn it off", lambda: _set_to(key, "false")))
        elif kind == "choice":
            for word in C.CHOICES[key]:
                options.append((f"Set it to {word}", lambda word=word: _set_to(key, word)))
        elif kind == "list":
            options.append(("Add an entry", lambda: _add(key, "The entry to add")))
            options.append(("Remove an entry", lambda: _remove(key)))
        else:
            options.append(("Change it", lambda: _set(key)))
        options.append(("Back to what is built in (or, in a folder, to the value for all folders)",
                        lambda: _unset(key)))
        return choose(f"{s.label}  ({key})", text, options)

    loop(screen)


def _shown(value: Any) -> str:
    """A value as the menu shows it: on and off for what is switched."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return _safe(S.shown(value))


def _line(key: str) -> Option:
    """A setting as one line of a list: its label and value now."""
    return (f"{S.SETTINGS[key].label}: {_shown(value_at(key))}"
            + ("" if S.SETTINGS[key].menu else "   (by command)"), lambda: setting(key))


# --------------------------------------------------------------------------
# The screens written by hand
# --------------------------------------------------------------------------

def _network_now() -> Tuple[str, List[str]]:
    from . import presets as PR

    cfg = C.effective(_raw(), None)
    return cfg["apptainer"].get("network", "host"), PR.normal(cfg["network"]["allow"])


def _network_words(mode: str, allow: Sequence[str]) -> str:
    from . import presets as PR

    if mode == "host":
        return "not limited: Claude reaches everything this machine reaches"
    if mode == "none":
        return "none: a box has no network at all"
    parts = [name if PR.state(name, allow) == "all" else f"part of {name}"
             for name in PR.PRESETS if PR.state(name, allow) != "none"]
    other = [e for e in allow if not PR.presets_of(e)]
    if other:
        parts.append(f"{len(other)} host(s) added by hand")
    return "limited to: " + (", ".join(parts) if parts else "nothing yet (Claude needs the preset claude)")


def _allow(names: Sequence[str]) -> None:
    """Allow presets or hosts: said in full, asked for with the word, then done by ``walls net allow``."""
    from . import presets as PR

    mode, allow = _network_now()
    try:
        wanted, hosts = PR.resolve(names)
    except PR.PresetError as exc:
        _say("  " + _safe(exc))
        return
    new = [e for name in wanted for e in PR.PRESETS[name].entries if e not in allow]
    new += [h for h in hosts if h not in allow and h not in new]
    if not new:
        _say("  On the list already.")
        return
    _say("  $ walls net allow " + " ".join(shlex.quote(n) for n in names))
    for name in wanted:
        _say(f"  {name}: {PR.PRESETS[name].opens}")
    for host in hosts:
        _say(f"  {_safe(host)}: {PR.describe(host, allow)[0]}")
    _say("  For boxes of all folders: " + _safe(", ".join(new)))
    if mode != "relay":
        _say("  (The network is not limited to the list now, so this has no effect yet.)")
    if confirmed(S.loosens("network.allow", allow, [*allow, *new])):
        said = captured(["net", "allow", "--yes", "--", *names])
        for line in said.splitlines():       # the preset's own text was shown above the question
            if line.startswith(("added to", "Note:", "This applies")):
                _say("  " + line)


def _allow_host() -> None:
    typed = _ask("Host name (Enter: none)")
    if typed:
        _allow([typed])


def _remove_host() -> None:
    _mode, allow = _network_now()
    if not allow:
        _say("  The list is empty.")
        return
    picked = choose("Remove a host from the list", [], [(_safe(e), (lambda e=e: e)) for e in allow],
                    back="Remove nothing")
    if picked is not BACK:
        run(["net", "remove", "--", picked])


def _network_mode(word: str) -> None:
    mode, _allow_list = _network_now()
    if mode == word:
        _say("  It is so already.")
        return
    _set_to("apptainer.network", word)


def network() -> None:
    """The network screen: limited or not, the presets, single hosts.  Its numbers never move."""
    from . import presets as PR

    def screen() -> Any:
        mode, allow = _network_now()
        text = ["Now: " + _network_words(mode, allow) + ".",
                "A box can also send data to every host it reaches."]
        options: List[Option] = [("Limit boxes to the hosts on the list" + ("   [so now]" if mode == "relay" else ""),
                                  lambda: _network_mode("relay"))]
        for name, preset in PR.PRESETS.items():
            on = PR.state(name, allow) == "all"
            part = "partly " if PR.state(name, allow) == "some" else ""
            options.append((f"{name}: {preset.label}   "
                            + ("[on the list: choose to remove]" if on else f"[{part or 'not '}on the list: choose to allow]"),
                            (lambda name=name: run(["net", "remove", name])) if on else (lambda name=name: _allow([name]))))
        options += [
            ("Allow another host (a name, such as example.org)", _allow_host),
            ("Remove a host from the list", _remove_host),
            ("Show the list", lambda: run(["net", "list"])),
            ("No network at all in a box" + ("   [so now]" if mode == "none" else ""), lambda: _network_mode("none")),
            ("No limits" + ("   [so now]" if mode == "host" else ""), lambda: _network_mode("host")),
        ]
        return choose("Network", text, options)

    loop(screen)


def folders() -> None:
    """The folders screen: what a box reads and writes beside the walled folder."""
    def screen() -> Any:
        text = [f"A box started here can change everything in {_safe(_here())}",
                "and nothing else of yours, except the folders added below."]
        return choose("Folders", text, [
            _line("mounts.ro"),
            _line("mounts.rw"),
            ("Add a folder a box can read", lambda: _add("mounts.ro", "The folder, as a path")),
            ("Add a folder a box can write", lambda: _add("mounts.rw", "The folder, as a path")),
        ])

    loop(screen)


def slurm() -> None:
    """The Slurm screen: on or off, and the limits, in the order of the table."""
    keys = [k for k, s in S.SETTINGS.items() if s.group == "slurm" and s.menu]

    def screen() -> Any:
        text = ["With Slurm jobs on, Claude can submit batch jobs from a box, within these limits.",
                "Each job runs in a box of its own on the same folder. 'walls doctor' (Check, on the first",
                "screen) says whether Slurm works for boxes started here."]
        return choose("Slurm jobs", text, [_line(key) for key in keys])

    loop(screen)


def allowed_now() -> None:
    """What a box started in the current folder would be told it may do."""
    out = captured(["--dry-run"])
    start = out.find("This is a walls box.")
    told = out[start if start >= 0 else 0:].split("# command:")[0].rstrip()
    _say()
    _say("What Claude is told in a box started here:" if start >= 0 else "")
    _say()
    _say(told if told else "  walls could not work out a box for this folder.")
    _say()
    _say("  (the same, with the command of the box: walls --dry-run)")


def refused() -> None:
    """What boxes asked for and did not get, and the presets that would open it."""
    from . import cli
    from . import relay as R

    def screen() -> Any:
        entries = R.read_log()
        offered: List[str] = []
        text: List[str] = []
        if entries:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                offered = cli._net_summary(entries) or []
            # the lines that name commands are for the command line; here they are the choices below
            text = [ln for ln in out.getvalue().splitlines()
                    if not ln.startswith(("To allow the preset", "Run 'walls net"))]
        else:
            text = ["The network relay has refused nothing so far."]
        text.append("A host in no preset is allowed by its name, typed by you: Network, 'Allow another host'.")
        options: List[Option] = [(f"Allow the preset {name}", lambda name=name: _allow([name])) for name in offered]
        options.append(("Show Slurm requests that were refused", lambda: run(["slurm", "log", "--refused"])))
        return choose("What was refused", text, options)

    loop(screen)


def claude() -> None:
    """Whether Claude Code is installed in the box home, and the commands around it."""
    from . import provision as P

    def screen() -> Any:
        cfg = C.effective(_raw(), os.getcwd())
        there = P.claude_installed(cfg)
        text = [f"Claude Code is {'installed' if there else 'not installed'} for boxes "
                f"({_safe(P.claude_binary(cfg))}).",
                "Start it in a project:  srun --pty walls -- claude    (without srun where there is no Slurm)",
                "It asks you to log in the first time."]
        return choose("Claude Code", text, [("Install Claude Code", lambda: run(["claude", "install"])),
                                            ("Update Claude Code", lambda: run(["claude", "update"]))])

    loop(screen)


def all_settings() -> None:
    """Every setting, by group, from the table."""
    def group(keys: Sequence[str], title: str) -> None:
        loop(lambda: choose(title, [], [_line(k) for k in keys]))

    loop(lambda: choose("All settings", ["What is set now, in full: walls config show"], [
        (title, (lambda keys=keys, title=title: group(keys, title))) for _g, title, keys in S.by_group()]))


def main() -> None:
    """The first level, until it is left."""
    from . import cli

    if os.environ.get("WALLS_BOX") or os.path.isdir("/walls/info"):
        raise click.ClickException("this is a walls box. Settings are changed outside the box: run "
                                   "'walls menu' in a terminal there.")
    cli._net_state()          # the installation check of a box start: a box must not have changed what runs here
    default_home = os.path.realpath(os.path.expanduser("~/.walls"))

    def screen() -> Any:
        mode, allow = _network_now()
        cfg = C.effective(_raw(), os.getcwd())
        more = len(cfg["mounts"]["ro"]) + len(cfg["mounts"]["rw"])
        text = ["What Claude can do in a box. Type a number and press Enter.",
                "Start Claude in a project:  srun --pty walls -- claude"]
        if os.path.realpath(str(C.walls_home())) != default_home:
            text.append(f"Settings file: {_safe(C.config_path())}")
        return choose("walls", text, [
            ("Network      " + _network_words(mode, allow), network),
            (f"Folders      the folder a box is started in, and {more} more", folders),
            ("Slurm jobs   " + ("on" if cfg["slurm"]["enabled"] else "off"), slurm),
            ("What a box started here is allowed now", allowed_now),
            ("What was refused", refused),
            ("Check the installation (walls doctor)", lambda: run(["doctor"])),
            ("Claude Code", claude),
            ("All settings", all_settings),
        ], back="Quit")

    try:
        loop(screen)
    except (click.Abort, EOFError):
        _say()
