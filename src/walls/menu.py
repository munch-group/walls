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
a change that weakens the wall is written only after the word ``yes`` was
typed.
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

#: The Slurm settings of the Slurm screen, in the order they are shown.
SLURM_KEYS = ("slurm.enabled", "slurm.max_jobs", "slurm.max_time", "slurm.max_mem", "slurm.max_cpus",
              "slurm.max_submissions_per_day", "slurm.max_array", "slurm.partitions", "slurm.account")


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
        _say("  Nothing was changed.")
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
    """Show one screen and do what is chosen; Enter alone, 0, b or q goes back.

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
        if answer.isdigit() and 1 <= int(answer) <= len(numbered):
            return numbered[int(answer) - 1][1]()
        _say(f"  A number from 0 to {len(numbered)}.")


def loop(screen: Callable[[], Any]) -> None:
    """Show *screen* again after each choice, until it is left."""
    while screen() is not BACK:
        pass


def _cfg() -> C.Config:
    from . import cli

    return cli._cfg(os.getcwd())


def _walled_here() -> bool:
    """Whether the current folder is one that boxes have been started in."""
    from . import walled as W

    here = os.path.realpath(os.getcwd())
    return any(e.path == here and e.kind == "folder" for e in W.entries())


def scope(key: str) -> Optional[List[str]]:
    """The arguments that say where a change of *key* counts, asked for when there is a choice.

    A setting that counts for all folders only, and a change made from a
    folder that is not walled, is for all folders.  None: the question was
    left without an answer.
    """
    if S.global_only(key) or not _walled_here():
        return ["--global"]
    here = _safe(os.path.realpath(os.getcwd()))
    picked = choose("Where should it count?", [], [
        (f"This folder only ({here})", lambda: []),
        ("All folders", lambda: ["--global"]),
    ], back="Do not change it")
    return None if picked is BACK else picked


def confirmed(reason: Optional[str]) -> bool:
    """Whether a change may be written: at once when it gives nothing away, else after the word ``yes``."""
    if not reason:
        return True
    _say(f"  This weakens the wall: {reason}.")
    _discard_typed_ahead()
    answer = click.prompt("  Type yes to change it", default="", show_default=False)
    if answer.strip().lower() != "yes":
        _say("  Nothing was changed.")
        return False
    return True


def _value(key: str) -> Any:
    section, name = C.split_key(key)
    return _cfg()[section][name]


def change(key: str, new: Any, args: Sequence[str]) -> Any:
    """Make one change of *key* by its command, after the question a weakening takes."""
    where = scope(key)
    if where is None:
        return None
    if confirmed(S.loosens(key, _value(key), new)):
        run([*args, *where])
    return None


def _ask(text: str) -> str:
    return click.prompt("  " + text, default="", show_default=False).strip()


def _set(key: str) -> Any:
    """Ask for a new value of a number or a text and set it."""
    typed = _ask(f"New value for {key} (Enter: leave it)")
    if not typed:
        return None
    try:
        new = C.parse_value(key, [typed])
        section, name = C.split_key(key)
        C.validate_table({section: {name: new}}, "this value")      # said here, before any question about it
    except C.ConfigError as exc:
        _say("  " + _safe(exc))
        return None
    return change(key, new, ["config", "set", key, typed])


def _add(key: str, what: str) -> Any:
    typed = _ask(f"{what} (Enter: none)")
    if not typed:
        return None
    return change(key, [*_value(key), typed], ["config", "add", key, typed])


def _remove(key: str) -> Any:
    have = list(_value(key))
    if not have:
        _say("  Nothing to remove.")
        return None
    picked = choose(f"Remove from {key}", [], [(_safe(v), (lambda v=v: v)) for v in have], back="Remove nothing")
    if picked is BACK:
        return None
    return change(key, [v for v in have if v != picked], ["config", "remove", key, picked])


def setting(key: str) -> None:
    """The screen of one setting: what it is, its value, and the changes its kind takes."""
    def screen() -> Any:
        s = S.SETTINGS[key]
        value = _value(key)
        text = [s.help] if s.help else []
        text += [f"Now: {_shown(value)}    (default: {_shown(C.default_of(key))})",
                 "For all folders only." if S.global_only(key) else
                 "Can differ per folder; you are asked where a change counts." if _walled_here() else
                 "A change here counts for all folders (no box was started in this folder yet)."]
        if not s.menu:
            text += ["Not changed in the menu: it switches a check of walls off, or says where walls keeps "
                     "its own files.", f"The command:  walls config set {key} VALUE"
                     + (" --global" if S.global_only(key) else "")]
            return choose(f"{s.label}  ({key})", text, [])
        kind = S.kind(key)
        options: List[Option] = []
        if kind == "bool":
            new = not value
            options.append((f"Turn it {'on' if new else 'off'}",
                            lambda: change(key, new, ["config", "set", key, "true" if new else "false"])))
        elif kind == "choice":
            for word in C.CHOICES[key]:
                if word != value:
                    options.append((f"Set it to {word}",
                                    lambda word=word: change(key, word, ["config", "set", key, word])))
        elif kind == "list":
            options.append(("Add an entry", lambda: _add(key, "The entry to add")))
            options.append(("Remove an entry", lambda: _remove(key)))
        else:
            options.append(("Change it", lambda: _set(key)))
        return choose(f"{s.label}  ({key})", text, options)

    loop(screen)


def _shown(value: Any) -> str:
    """A value as the menu shows it: on and off for what is switched."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return _safe(S.shown(value))


def _line(key: str) -> Option:
    """A setting as one line of a list: its label and value now."""
    return (f"{S.SETTINGS[key].label}: {_shown(_value(key))}", lambda: setting(key))


# --------------------------------------------------------------------------
# The screens written by hand
# --------------------------------------------------------------------------

def _network_now() -> Tuple[str, List[str]]:
    from . import presets as PR

    cfg = _cfg()
    return cfg["apptainer"].get("network", "host"), PR.normal(cfg["network"]["allow"])


def _network_words(mode: str, allow: Sequence[str]) -> str:
    from . import presets as PR

    if mode == "host":
        return "not limited: Claude reaches everything this machine reaches"
    if mode == "none":
        return "none: a box has no network at all"
    on = [name for name in PR.PRESETS if PR.state(name, allow) == "all"]
    other = [e for e in allow if not PR.presets_of(e)]
    return ("limited to: " + (", ".join(on) if on else "nothing yet")
            + (f", and {len(other)} host(s) added by hand" if other else ""))


def network() -> None:
    """The network screen: limited or not, the presets, single hosts."""
    from . import presets as PR

    def screen() -> Any:
        mode, allow = _network_now()
        text = ["Network of a box: " + _network_words(mode, allow) + ".",
                "A box can also send data to every host it reaches. Changes count for boxes started after them."]
        options: List[Option] = []
        key = "apptainer.network"
        if mode != "relay":
            options.append(("Limit boxes to the list of hosts",
                            lambda: change(key, "relay", ["config", "set", key, "relay"])))
        for name, preset in PR.PRESETS.items():
            state = PR.state(name, allow)
            if state == "all":
                options.append((f"Remove {name}: {preset.label}  [on the list]", lambda name=name: run(["net", "remove", name])))
            else:
                mark = "  [partly on the list]" if state == "some" else ""
                options.append((f"Allow {name}: {preset.label}{mark}", lambda name=name: run(["net", "allow", name])))
        options.append(("Allow another host (a name, such as example.org)", _allow_host))
        if allow:
            options.append(("Remove a host from the list", lambda: _remove_host(allow)))
        options.append(("Show the list", lambda: run(["net", "list"])))
        if mode != "none":
            options.append(("No network at all in a box", lambda: change(key, "none", ["config", "set", key, "none"])))
        if mode != "host":
            options.append(("No limits", lambda: change(key, "host", ["config", "set", key, "host"])))
        return choose("Network", text, options)

    loop(screen)


def _allow_host() -> None:
    typed = _ask("Host name (Enter: none)")
    if typed:
        run(["net", "allow", typed])


def _remove_host(allow: Sequence[str]) -> None:
    picked = choose("Remove a host from the list", [], [(_safe(e), (lambda e=e: e)) for e in allow],
                    back="Remove nothing")
    if picked is not BACK:
        run(["net", "remove", picked])


def folders() -> None:
    """The folders screen: what a box reads and writes beside the walled folder."""
    def screen() -> Any:
        here = _safe(os.path.realpath(os.getcwd()))
        text = [f"A box started here can change everything in {here}",
                "and nothing else of yours, except the folders added below."]
        return choose("Folders", text, [
            _line("mounts.ro"),
            _line("mounts.rw"),
            ("Add a folder a box can read", lambda: _add("mounts.ro", "The folder, as a path")),
            ("Add a folder a box can write", lambda: _add("mounts.rw", "The folder, as a path")),
        ])

    loop(screen)


def slurm() -> None:
    """The Slurm screen: on or off, and the limits."""
    def screen() -> Any:
        text = ["With Slurm jobs on, Claude can submit batch jobs from a box, within these limits.",
                "Each job runs in a box of its own on the same folder."]
        return choose("Slurm jobs", text, [_line(key) for key in SLURM_KEYS])

    loop(screen)


def allowed_now() -> None:
    """What a box started in the current folder would be told it may do."""
    out = captured(["--dry-run"])
    told = out.split("# command:")[0].rstrip()
    _say()
    _say(told if told else "  walls could not work out a box for this folder.")
    _say()
    _say("  (the same: walls --dry-run)")


def refused() -> None:
    """What boxes asked for and did not get, and the presets that would open it."""
    from . import cli
    from . import relay as R

    def screen() -> Any:
        _say()
        entries = R.read_log()
        offered: List[str] = []
        if entries:
            offered = cli._net_summary(entries) or []
        else:
            _say("  The network relay has refused nothing so far.")
        options: List[Option] = [(f"Allow the preset {name}", lambda name=name: run(["net", "allow", name]))
                                 for name in offered]
        options.append(("Show Slurm requests that were refused", lambda: run(["slurm", "log", "--refused"])))
        return choose("What was refused", ["A host in no preset is allowed by its name, typed by you: "
                                           "Network, 'Allow another host'."], options)

    loop(screen)


def claude() -> None:
    """Whether Claude Code is installed in the box home, and the commands around it."""
    from . import provision as P

    def screen() -> Any:
        cfg = _cfg()
        there = P.claude_installed(cfg)
        text = [f"Claude Code is {'installed' if there else 'not installed'} for boxes "
                f"({_safe(P.claude_binary(cfg))}).",
                "Start it in a project:  srun --pty walls -- claude    (without srun where there is no Slurm)",
                "It asks you to log in the first time."]
        options: List[Option] = [("Update Claude Code", lambda: run(["claude", "update"]))] if there else \
            [("Install Claude Code", lambda: run(["claude", "install"]))]
        return choose("Claude Code", text, options)

    loop(screen)


def all_settings() -> None:
    """Every setting, by group, from the table."""
    def group(keys: Sequence[str], title: str) -> None:
        loop(lambda: choose(title, [], [
            (f"{S.SETTINGS[k].label}: {_shown(_value(k))}" + ("" if S.SETTINGS[k].menu else "   (by command)"),
             (lambda k=k: setting(k))) for k in keys]))

    loop(lambda: choose("All settings", [], [
        (title, (lambda keys=keys, title=title: group(keys, title))) for _g, title, keys in S.by_group()]))


def main() -> None:
    """The first level, until it is left."""
    from . import cli

    if os.environ.get("WALLS_BOX"):
        raise click.ClickException("this is a walls box. Settings are changed outside the box: run "
                                   "'walls menu' in a terminal there.")
    cli._net_state()          # the installation check of a box start: a box must not have changed what runs here
    default_home = os.path.realpath(os.path.expanduser("~/.walls"))

    def screen() -> Any:
        mode, allow = _network_now()
        cfg = _cfg()
        more = len(cfg["mounts"]["ro"]) + len(cfg["mounts"]["rw"])
        text = ["What Claude can do in a box. A number and Enter chooses; Enter alone goes back."]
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
