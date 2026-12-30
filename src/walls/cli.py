"""The ``walls`` command line interface."""

from __future__ import annotations

import os
import shutil
import re
import shlex
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import selfcheck

selfcheck.at_start()   # before anything outside the standard library is imported

import click  # noqa: E402

from . import __version__
from . import config as C
from . import glibc as G
from . import images as I
from . import provision as P
from . import hostenv
from . import walled as W
from .launch import (NO_PRIVATE_PID, NO_PRIVATE_PID_RELAY, RELAY_SHARED_PID, Launch, LaunchError, build_command, check_image, check_writable, execute,
                     mount_problem, own_keyring, private_pid_supported, seed_record)

_FOLDER_HELP = "Apply to the folder DIR instead of the current folder."
_GLOBAL_HELP = "Apply globally instead of to the current folder."


def _scope_options(fn):
    """Add --global and --folder DIR to a command that changes settings."""
    fn = click.option("--folder", is_flag=False, flag_value=".", metavar="DIR", help=_FOLDER_HELP)(fn)
    return click.option("--global", "global_", is_flag=True, help=_GLOBAL_HELP)(fn)


def _scope(global_: bool, folder: Optional[str], check: bool = False) -> Optional[str]:
    """Return the folder a setting applies to, or None for a global setting.

    Without --global and --folder that is the current folder.  With *check*
    (commands that make a setting) a folder named through a link that a box
    could have made is refused: the setting is stored under the real path.
    """
    if global_ and folder is not None:
        _fail("use either --global or --folder, not both")
    if global_:
        return None
    if folder is not None and check:
        why = mount_problem(folder, _cfg(), also=[os.getcwd()])
        if why:
            _fail(f"--folder {W.printable(folder)}: {why}")
    return folder if folder is not None else os.getcwd()


def _check_setting(key: str, values: Sequence[str]) -> None:
    """Refuse a setting that names a path a box could have prepared.

    The configuration stores resolved paths, so a link that is there when
    the setting is made is gone by the time a box starts: it is looked at
    here, in the values as they were typed.
    """
    cfg = _cfg()
    try:
        if key in C.PATH_LIST_KEYS:
            for v in values:
                why = mount_problem(v, cfg, also=[os.getcwd()])
                if why:
                    _fail(f"{key}: cannot mount {W.printable(v)}: {why}")
        elif key in C.PATH_KEYS:
            for v in values:
                given = os.path.abspath(os.path.expanduser(v))
                bad = W.bad_character(given) or W.bad_character(os.path.realpath(given))
                if bad:
                    _fail(f"{key}: {W.printable(v)} has {bad} in its path")
                known = [e.path for e in W.entries() if e.kind in ("folder", "rw")] + [os.getcwd()]
                for form in W.steps(given):
                    place = next((p for p in known if W.is_within(form, p)), None) or W.learn(form, W.work_roots(cfg))
                    if place:
                        _fail(f"{key}: {W.printable(v)} is in {place}, a folder a box can write to. "
                              "walls keeps its own folders where no box reaches them.")
        elif key == "image.default":
            for v in values:
                check_image(I.image_path(cfg, v), cfg, also=[os.getcwd()])
    except LaunchError as exc:
        _fail(f"{key}: {exc}")


def _where(folder: Optional[str]) -> str:
    return f" for {C.folder_key(folder)}" if folder is not None else " (global)"


def _shown(text: str) -> str:
    """*text* as it is safe to print: control characters replaced by ``?``.

    Warnings, the dry run and ``walls check`` name folders and programs on
    the ``PATH``, and a box chooses the names of those in its folder.  Line
    breaks and tabs are kept.
    """
    return "".join(c if c in "\n\t" or c.isprintable() else "?" for c in text)


def _fail(msg: str) -> None:
    raise click.ClickException(_shown(msg))


def _image_run(cfg: C.Config, cmd: List[str]) -> int:
    """Run a pull or a build, with a session keyring of its own (or not at all)."""
    try:
        own_keyring()
    except LaunchError as exc:
        _fail(str(exc))
    return I.run(cmd)


def _load_raw() -> C.Config:
    try:
        return C.load_raw()
    except C.ConfigError as exc:
        _fail(str(exc))
    return {}  # pragma: no cover


def _cfg(folder: Optional[os.PathLike | str] = None) -> C.Config:
    return C.effective(_load_raw(), folder)


class WallsGroup(click.Group):
    """The group ``walls``: its help without arguments, and what stands after the ``--`` of ``walls run``.

    Everything after that ``--`` is the command to run in the box.
    """

    def parse_args(self, ctx: click.Context, args: List[str]) -> List[str]:
        if not args:
            args = ["--help"]
        if args[0] == "--":         # click would drop it, and take 'claude' after it for the command of that name
            raise click.UsageError("A box is started with 'walls run': walls run -- COMMAND", ctx)
        if args[0] == "run" and "--" in args:
            i = args.index("--")
            ctx.meta["walls.command"] = args[i + 1:]
            args = args[:i]
        return super().parse_args(ctx, args)

    def resolve_command(self, ctx: click.Context, args: List[str]) -> tuple:
        """Refuse a name that is no command: click 8.1 took one that starts with ``/`` for an option, and gave the help."""
        if self.get_command(ctx, args[0]) is None and not ctx.resilient_parsing:
            ctx.fail(f"No such command {args[0]!r}.")
        return super().resolve_command(ctx, args)


@click.group(cls=WallsGroup, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="walls")
def walls() -> None:
    """Wall in Claude Code (or anything else) to the current folder.

    `walls run` in a project folder starts a bash shell in an Apptainer box
    where only that folder is writable (at its own path). Start `claude` there.

    \b
    First time:   walls setup
    Every time:   cd my-project && walls run
    Run a tool:   walls run -- claude
    More access:  walls run --ro /data/ref
    To keep it:   walls config add mounts.ro /data/ref
    """


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------

@walls.command(context_settings={"help_option_names": ["-h", "--help"]},
               options_metavar="[OPTIONS] [-- COMMAND [ARGS]...]")
@click.option("--ro", "ro", multiple=True, type=click.Path(exists=True, file_okay=False),
              help="Extra folder to mount read-only (repeatable).")
@click.option("--rw", "rw", multiple=True, type=click.Path(exists=True, file_okay=False),
              help="Extra folder to mount read-write (repeatable).")
@click.option("--image", help="Image name or .sif path (default: image.default). The file must lie outside every folder a box can write; keep images in the images folder.")
@click.option("--aliases/--no-aliases", default=None, help="Import all host aliases, or none (not even the colour aliases).")
@click.option("--host-path/--no-host-path", default=None, help="Mount the folders on the host PATH read-only and add them to the box PATH (default: on, see path.mount_host_path).")
@click.option("--private-pid/--no-private-pid", default=None, help="Override apptainer.private_pid.")
@click.option("--workdir", "workdir", default=None, metavar="host|PATH",
              help="Where the folder is mounted in the box: 'host' for its real "
                   "path (the default), or an absolute path such as /work.")
@click.option("--slurm/--no-slurm", "slurm", default=None,
              help="Give the box controlled access to Slurm, or none (default: slurm.enabled).")
@click.option("--dry-run", is_flag=True, help="Print the apptainer command and rcfile; start nothing.")
@click.pass_context
def run(ctx: click.Context, ro: Sequence[str], rw: Sequence[str],
        image: Optional[str], aliases: Optional[bool], host_path: Optional[bool],
        private_pid: Optional[bool], workdir: Optional[str], slurm: Optional[bool],
        dry_run: bool) -> None:
    """Start a box in the current folder: a shell, or a command.

    Anything after `--` is run in the box instead of an interactive bash.

    \b
    A shell:      walls run
    Claude Code:  walls run -- claude
    """
    cwd = Path.cwd()
    cfg = _cfg(cwd)
    if aliases is not None:
        cfg["shell"]["import_aliases"] = aliases
        if not aliases:
            cfg["shell"]["import_color_aliases"] = False
    if host_path is not None:
        cfg["path"]["mount_host_path"] = host_path
    if private_pid is not None:
        cfg["apptainer"]["private_pid"] = private_pid
    if workdir is not None:
        if workdir != "host" and not workdir.startswith("/"):
            _fail("--workdir must be 'host' or an absolute path")
        cfg["mounts"]["workdir"] = workdir
    if slurm is not None:
        cfg["slurm"]["enabled"] = slurm
    command = ctx.meta.get("walls.command", [])

    net: Dict[str, str] = {}
    # once, for the box and the boxes of its jobs
    who = _git_identity(cfg, cwd, rw)

    def build(**kw) -> Launch:
        """Build the launch; the Slurm session adds or overrides arguments."""
        build_cfg = cfg
        if kw.pop("private_pid", False):
            build_cfg = C.merge(cfg, {"apptainer": {"private_pid": True}})
        if kw.pop("relay", True):
            # not for the box of a job (the broker says relay=False): it has no network
            for name, value in net.items():
                kw.setdefault(name, value)
        kw.setdefault("command", command)
        kw.setdefault("identity", who.text)
        kw.setdefault("apptainer", "apptainer" if dry_run else None)
        return build_command(build_cfg, cwd, ro, rw, kw.pop("command"), image, **kw)

    if not dry_run:
        _claude_for_this_folder(cfg, command, private_pid)
    broker = None
    session_warnings: List[str] = []
    try:
        if not dry_run:
            # before the probes run a program from the image
            own_keyring()
        if cfg["apptainer"].get("network", "host") == "relay":
            net.update(_start_relay(cfg, cwd, build, dry_run))
        if cfg["slurm"]["enabled"]:
            from . import broker as B  # only needed for a box with Slurm access

            session = B.open_session(build, cfg, dry_run=dry_run, raw=_load_raw())
            launch, broker, session_warnings = session.launch, session.broker, session.warnings
        else:
            launch = build()
    except LaunchError as exc:
        _fail(str(exc))
    warnings = [*launch.warnings, *session_warnings]
    if who.fault:
        warnings.append(f"git in this box does not have your name and email: {who.why}")
    if launch.path_entries:
        # a dry run starts nothing, so it only uses a remembered image version
        have = G.image_glibc(launch.image, None if dry_run else launch.argv[0], env=launch.env())
        glibc_warning = G.launch_warning(G.host_glibc(), have,
                                         G.remembered_programs(launch.image, launch.path_entries))
        if glibc_warning:
            warnings.append(glibc_warning)
    writable = writable_path_note(launch.left_out)
    if writable:
        warnings.append(writable)
    chosen_here = "network" in _load_raw().get("folders", {}).get(C.folder_key(cwd), {}).get("apptainer", {})
    if _network_unset(_load_raw()) and not chosen_here and not dry_run:
        click.echo("walls: note: the network of boxes was never chosen, so this box reaches everything you reach "
                   "from this machine. 'walls setup' at a terminal asks (or: 'walls setup --network packages').", err=True)
    for w in warnings:
        click.echo(_shown(f"walls: warning: {w}"), err=True)
    if launch.path_alone and (dry_run or _first_time_told(launch)):
        click.echo(_shown(_alone_note(launch.path_alone)), err=True)
    if dry_run:
        click.echo(_shown(f"# rcfile {launch.rcfile} (bound read-only at /walls/bashrc):"))
        click.echo(_shown(launch.rcfile_text))
        click.echo("# what the box is told about itself (/walls/info/info.txt"
                   + (", and /etc/claude-code/CLAUDE.md points Claude Code to it" if launch.instructions
                      else "; claude.instructions is off") + "):")
        click.echo(_shown(launch.info_text))
        click.echo("# command:")
        click.echo(_shown(launch.shell_command()))
        return
    try:
        execute(launch, broker)
    except LaunchError as exc:
        if broker is not None:
            broker.close()
        msg = str(exc)
        if msg == NO_PRIVATE_PID and broker is not None:
            msg += " A box that shares the host's processes gets no Slurm access: add --no-slurm too."
        _fail(msg)


def _git_identity(cfg: C.Config, cwd: Path, rw: Sequence[str] = ()) -> Any:
    """The user's name and email for git in a box of *cwd* (`walls.identity.Identity`)."""
    from . import identity as ID

    if not cfg["git"]["identity"]:
        return ID.Identity(why="git.identity is off")
    return ID.read([cwd, *rw, *(os.path.expanduser(p) for p in cfg["mounts"]["rw"])])


#: How `walls.hostenv.build` words a PATH entry it leaves out.
_PATH_NOTE = re.compile(r"PATH entry (.*) is not used for host programs: a box can write there")


def writable_path_note(left_out: Sequence[str]) -> Optional[str]:
    """One warning for the folders on the host ``PATH`` that a box can write, or None.

    walls itself does not run programs from them (`walls.hostenv`).  The
    user's own shell does: a box can put a program called ``ls`` or ``git``
    there, and the next command the user types on the host runs it.
    """
    entries = [m.group(1) for m in map(_PATH_NOTE.fullmatch, left_out) if m]
    if not entries:
        return None
    shown = ", ".join(entries[:3]) + (f" and {len(entries) - 3} more" if len(entries) > 3 else "")
    return (f"your PATH has {len(entries)} folder(s) that a box can write ({shown}). walls runs nothing from "
            "there, but your own shell does: a box can put a program there under the name of a command you "
            "use. Take them off your PATH on the host, or do not wall the folder they are in. "
            "'walls check' lists them.")


def _alone_note(alone: list) -> str:
    """What to say about host PATH folders that are mounted without their parent."""
    lines = ["walls: note: these folders on your PATH are in the box without the folder they lie in. "
             "A program there that needs files beside its bin folder will not work in the box:"]
    lines += [f"  {entry}" for entry, _parent in alone]
    lines.append("To put a parent folder into the boxes of this folder, read-only and with all it holds: "
                 "'walls config add path.parents FOLDER' (with --global: of every folder). "
                 "'walls check' lists them again.")
    return "\n".join(lines)


def _first_time_told(launch) -> bool:
    """Whether the note on PATH folders without their parent is new for this folder.

    It is printed once per walled folder and list of folders, not at every
    start.  What was told is kept in the walls home; when that cannot be
    written the note is printed again.
    """
    import hashlib
    import json

    told = C.walls_home() / "cache" / "path-alone-told.json"
    key = str(launch.cwd)
    now = hashlib.sha1("\n".join(sorted(e for e, _p in launch.path_alone)).encode()).hexdigest()
    try:
        seen = json.loads(told.read_text())
    except (OSError, ValueError):
        seen = {}
    if not isinstance(seen, dict) or seen.get(key) == now:
        return not isinstance(seen, dict)
    seen[key] = now
    try:
        told.parent.mkdir(parents=True, exist_ok=True)
        told.write_text(json.dumps(seen))
    except OSError:
        pass
    return True


@walls.command("job-run", hidden=True)
@click.argument("spec_dir")
def job_run(spec_dir: str) -> None:
    """Run a job submitted from a box (the job itself calls this)."""
    from . import broker as B

    try:
        B.job_run(spec_dir)
    except (LaunchError, OSError, ValueError, KeyError) as exc:
        _fail(f"cannot start the job's box: {exc}")


# --------------------------------------------------------------------------
# slurm
# --------------------------------------------------------------------------

@walls.group("slurm")
def slurm_group() -> None:
    """Look at the jobs that boxes have submitted to Slurm.

    These commands are for the host: a box cannot run them. Slurm access
    itself is turned on with 'walls run --slurm' or 'walls config set
    slurm.enabled true', and its limits are the slurm.* settings.
    """


def _ledger_lock():
    """Lock the ledger, so that no box submits meanwhile; fails if that takes too long."""
    import contextlib

    from . import broker as B

    root = B.ledger_root()
    (root / "jobs").mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def locked():
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(B.ledger_lock(root))
            except B.LockTimeout as exc:
                _fail(f"the record of jobs from boxes has been locked by {exc} for over {B.LOCK_WAIT:.0f} "
                      "seconds; nothing was removed. If that process is stuck, end it and try again.")
            yield

    return locked()


@slurm_group.command("jobs")
@click.option("-n", "--last", "count", type=click.IntRange(min=1), default=20, show_default=True,
              help="Show this many of the latest submissions.")
def slurm_jobs(count: int) -> None:
    """List the jobs submitted from boxes, with their state in Slurm."""
    import datetime

    from . import broker as B

    jobs = B.ledger_jobs()[-count:]
    if not jobs:
        click.echo("No jobs have been submitted from a box (or their records were pruned).")
        return
    try:
        tools, run = B.host_slurm(_cfg())
        states, _live = B.job_states(jobs, tools, run)
    except LaunchError:
        states = {}
    # "submitted from" is the directory in the box that sbatch was run in, as the box gave it
    rows = [("JOBID", "STATE", "SUBMITTED", "NAME", "SUBMITTED FROM")]
    for j in jobs:
        when = datetime.datetime.fromtimestamp(j.submitted).strftime("%Y-%m-%d %H:%M")
        rows.append((j.job_id, states.get(j.job_id, "unknown"), when, B.printable(j.name),
                     B.printable(j.submit_dir)))
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    for r in rows:
        click.echo("  ".join(r[i].ljust(widths[i]) for i in range(4)) + "  " + r[4])


def slurm_requests(refused: bool) -> List[dict]:
    """The Slurm requests of boxes in the log, oldest first; with *refused* those that were refused or failed."""
    import json

    from . import broker as B

    try:
        lines = (B.ledger_root() / "broker.log").read_text().splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and (entry.get("exit") or not refused):
            entries.append(entry)
    return entries


def slurm_command(entry: dict) -> str:
    """The command of an entry of `slurm_requests`, safe to print: what is in it came from a box."""
    from . import broker as B

    args = [shlex.quote(B.printable(str(a))) for a in entry.get("args", [])]
    return " ".join([B.printable(str(entry.get("cmd", ""))), *args])


@slurm_group.command("log")
@click.option("-n", "--last", "count", type=click.IntRange(min=1), default=30, show_default=True,
              help="Show this many of the latest requests.")
@click.option("--refused", is_flag=True, help="Show only requests that were refused or failed.")
def slurm_log(count: int, refused: bool) -> None:
    """Show the Slurm requests boxes have made, accepted or not."""
    from . import broker as B

    entries = slurm_requests(refused)
    if not entries:
        click.echo("No requests recorded.")
        return
    for e in entries[-count:]:
        mark = "ok  " if not e.get("exit") else f"x{e.get('exit'):<3}"
        click.echo(f"{B.printable(str(e.get('time', '')))}  {mark} {slurm_command(e)}".rstrip())
        if e.get("message"):
            for part in str(e["message"]).strip().splitlines():
                click.echo(f"    {B.printable(part)}")


@walls.group("net")
def net_group() -> None:
    """Choose which hosts boxes reach; see what they were refused.

    With apptainer.network = relay a box reaches only the hosts of the
    list network.allow. 'walls net allow python' adds a preset of hosts
    to it, 'walls net list' shows it, and 'walls net log --summary' shows
    what boxes asked for and did not get (recorded in
    ~/.walls/net/relay.log).
    """


_HERE = object()


def _net_state(folder: object = _HERE) -> tuple:
    """The network setting and the list, and a refusal when walls is installed where a box writes.

    Parameters
    ----------
    folder
        The folder whose boxes are meant (the current one when not given),
        or None for what holds for all folders.
    """
    from . import hostenv, selfcheck

    cfg = _cfg(os.getcwd() if folder is _HERE else folder)        # type: ignore[arg-type]
    why = selfcheck.install_problem(hostenv.checker(cwd=False), [], allow=bool(cfg["install"]["allow_writable"]))
    if why:
        _fail(why)
    from . import presets as PR

    return cfg["apptainer"].get("network", "host"), PR.normal(cfg["network"]["allow"])


def _net_own(folder: Optional[str]) -> List[str]:
    """The entries of the list as written for *folder* itself (None: for all folders), as typed there."""
    table = _load_raw()
    if folder is not None:
        table = table.get("folders", {}).get(C.folder_key(folder), {})
    return [str(raw) for raw in table.get("network", {}).get("allow", [])]


def _as_written(entries: Sequence[str], folder: Optional[str]) -> List[str]:
    """The entries written for *folder* (None: all folders), as typed there, that are *entries* to the relay."""
    from . import presets as PR

    return [raw for raw in _net_own(folder) if PR.normal([raw])[0] in entries]


def _net_note(network: str) -> None:
    if network != "relay":
        click.echo("Note: " + ("the network of boxes is not limited now" if network == "host" else
                               "boxes have no network at all now")
                   + f" (apptainer.network is '{network}'), so this list has no effect. To limit boxes to the "
                     "list: walls config set apptainer.network relay --global")
    else:
        click.echo("This applies to boxes started from now on. Quit Claude (/exit) and close its box, then start it the way you did before with --continue added (claude --continue).")


@net_group.command("allow")
@click.argument("names", nargs=-1, required=True, metavar="NAME|HOST...")
@click.option("--yes", "-y", is_flag=True, help="Do not ask before allowing what data could be sent to.")
@_scope_options
def net_allow(names: Sequence[str], yes: bool, global_: bool, folder: Optional[str]) -> None:
    """Let boxes reach a preset of hosts, or a host.

    NAME is a preset: 'walls net list --presets' shows them and what each
    opens. HOST is a host name, reached over https (port 443). The entries
    are added to network.allow for the boxes of the current folder, or
    with --global for the boxes of all folders; they count when
    apptainer.network is relay. A folder's hosts add to those for all
    folders.

    The relay cannot tell reading from writing: a box can send what it
    reads to any host on the list that takes it. walls asks before it adds
    a preset that says so, or a host it does not know.
    """
    from . import presets as PR

    folder = _scope(global_, folder, check=True)
    network, allow = _net_state(folder)
    try:
        wanted, hosts = PR.resolve(names)
    except PR.PresetError as exc:
        _fail(str(exc))
    adding: List[str] = []
    ask = False
    for name in wanted:
        preset = PR.PRESETS[name]
        new = [e for e in preset.entries if e not in allow and e not in adding]
        click.echo(f"{name}: {preset.label}")
        click.echo(f"  {preset.opens}")
        for entry in preset.entries:
            click.echo(f"    {entry}" + ("" if entry in new else "    (on the list already)"))
        adding += new
        ask = ask or (preset.sends and bool(new))
    for entry in hosts:
        if entry in allow or entry in adding:
            click.echo(f"{entry}: on the list already")
            continue
        said, _preset = PR.describe(entry, allow)
        click.echo(f"{entry}: {said}")
        adding.append(entry)
        holders = PR.presets_of(entry)
        ask = ask or not holders or any(PR.PRESETS[n].sends for n in holders)
    if not adding:
        click.echo("Nothing to add.")
        _net_note(network)
        return
    _github_guard(C.add_values, folder, "network.allow", adding)       # before the question, not after a yes
    if ask and not yes:
        click.echo("Every box of every folder could send data there, also folders with other data than this one."
                   if folder is None else
                   f"Every box started in {W.printable(C.folder_key(folder))} could send data there.")
        if not click.confirm("Allow it?", default=False):
            click.echo("Nothing was changed.")
            sys.exit(1)
    _edit(C.add_values, folder, "network.allow", adding)
    click.echo(f"added to network.allow{_where(folder)}: {', '.join(adding)}")
    _net_note(network)


@net_group.command("remove")
@click.argument("names", nargs=-1, required=True, metavar="NAME|HOST...")
@_scope_options
def net_remove(names: Sequence[str], global_: bool, folder: Optional[str]) -> None:
    """Take a preset of hosts, or a host, off the list boxes reach.

    Off the list of the current folder, or with --global off the list for
    all folders. An entry that another preset on the list holds stays. A
    host can be given as it stands on the list (host:port).
    """
    from . import presets as PR
    from . import relay as R

    folder = _scope(global_, folder)
    network, allow = _net_state(folder)
    own = PR.normal(_net_own(folder))
    elsewhere: List[str] = []
    removing: List[str] = []
    for name in names:
        if name in PR.PRESETS:
            gone, kept = PR.removable(name, allow)
            removing += [e for e in gone if e not in removing and e in own]
            elsewhere += [e for e in gone if e not in own and e not in elsewhere]
            for entry in kept:
                click.echo(f"{entry} stays: another preset on the list holds it")
            continue
        try:   # as it stands on the list: any port, an address too
            entry = R.check_entry(name if name.startswith("[") or ":" in name else name + ":443")
        except ValueError as exc:
            _fail(f"{name!r} is not the name of a preset ({', '.join(PR.PRESETS)}) and not a host: {exc}")
        if entry in own and entry not in removing:
            removing.append(entry)
        elif entry in allow and entry not in elsewhere:
            elsewhere.append(entry)
        elif entry not in allow:
            click.echo(f"{entry} is not on the list")
    for entry in elsewhere:      # with a folder: what is left is written for all folders
        click.echo(f"{entry} stays: it is allowed for all folders. To take it off there: "
                   f"walls net remove {entry} --global")
    if not removing:
        click.echo("Nothing to remove.")
        _net_note(network)
        return
    _edit(C.remove_values, folder, "network.allow", _as_written(removing, folder))
    click.echo(f"removed from network.allow{_where(folder)}: {', '.join(removing)}")
    _net_note(network)


@net_group.command("list")
@click.option("--presets", "show_presets", is_flag=True, help="Show every preset, its hosts and what it opens.")
def net_list(show_presets: bool) -> None:
    """Show what boxes reach: the list, by preset.

    With --presets: the presets of this walls version, whether on the list
    or not.
    """
    from . import presets as PR

    network, allow = _net_state()
    if show_presets:
        for name, preset in PR.PRESETS.items():
            mark = {"all": "on the list", "some": "partly on the list", "none": "not on the list"}[PR.state(name, allow)]
            click.echo(f"{name}: {preset.label}  [{mark}]")
            click.echo(f"  {preset.opens}")
            for entry in preset.entries:
                click.echo(f"    {entry}")
            if PR.state(name, allow) != "all":
                click.echo(f"  walls net allow {name}")
        return
    said = {"host": "everything this machine reaches (apptainer.network is 'host'; the list below counts for nothing)",
            "none": "nothing (apptainer.network is 'none'; the list below counts for nothing)",
            "relay": "only the hosts below (apptainer.network is 'relay')"}[network]
    click.echo(f"Boxes reach: {said}")
    click.echo(f"(boxes started in {W.printable(C.folder_key(os.getcwd()))}: what is set for this folder and "
               "for all folders)")
    left = list(allow)
    for name in PR.PRESETS:
        preset, st = PR.PRESETS[name], PR.state(name, allow)
        if st == "none":
            continue
        click.echo(f"{name} ({preset.label})" + ("" if st == "all" else
                                                  f": only part of it; 'walls net allow {name}' adds the rest"))
        for entry in preset.entries:
            if entry in allow:
                click.echo(f"    {_shown(entry)}")
                if entry in left:
                    left.remove(entry)
    if left:
        click.echo("added by hand:" if any(PR.presets_of(e) for e in left) else "in no preset (added by hand):")
        for entry in left:
            click.echo(f"    {_shown(entry)}")
    if not allow:
        click.echo("    (the list is empty)")
    for entry, preset, version, why in PR.retired(allow):
        click.echo(f"{entry} is no longer in the preset '{preset}' (since {version}: {why}). "
                   f"To take it off: walls net remove {entry}")
    missing = [n for n in PR.PRESETS if PR.state(n, allow) == "none"]
    if missing:
        click.echo(f"Not on the list: {', '.join(missing)}  ('walls net list --presets' shows what each opens)")


@net_group.command("log")
@click.option("-n", "--last", "count", type=click.IntRange(min=1), default=30, show_default=True,
              help="Show this many of the latest entries.")
@click.option("--here", is_flag=True, help="Show only what boxes of the current folder were refused.")
@click.option("--summary", is_flag=True, help="One line per target, with what walls knows about it.")
def net_log(count: int, here: bool, summary: bool) -> None:
    """Show what boxes asked the network relay for and did not get.

    One line per refusal: the time, the status answered, the target as
    host:port, the reason, and the walled folder of the box.  A target is
    recorded once per box, and nothing of a connection that was made.  To
    let boxes reach more: walls net allow NAME|HOST ('walls net log --summary'
    says what walls knows about each target)
    """
    from . import broker as B
    from . import relay as R

    entries = R.read_log()
    if here:
        key = C.folder_key(os.getcwd())
        entries = [e for e in entries if e.get("folder") == key]
    if not entries:
        click.echo("Nothing recorded.")
        return
    if summary:
        _net_summary(entries)
        return
    for e in entries[-count:]:
        # the log is written by walls, but the targets in it came from a box
        target = B.printable(str(e.get("target") or "-"))
        status = e.get("status") or "-"
        click.echo(f"{B.printable(str(e.get('time', '')))}  {status!s:>3}  {target}  "
                   f"{B.printable(str(e.get('reason', '')))}  ({B.printable(str(e.get('folder', '')))})")
    click.echo("What these are and what to do: walls net log --summary")


@dataclass
class RefusedHost:
    """One target boxes were refused because it is not on the list, with what walls knows about it."""

    #: ``host:port``; a box chose it.
    target: str
    #: What walls knows about it.
    said: str
    #: The preset that would allow it, or None.
    preset: Optional[str]
    #: Whether read-only GitHub, which is off, would do for it.
    github: bool
    #: The folders whose boxes asked for it.
    folders: set

    @property
    def unknown(self) -> bool:
        """Whether walls does not know the host."""
        return self.said.startswith("not known to walls")


def refused_hosts(entries: Sequence[dict], allow: Sequence[str], reads_github: bool) -> Tuple[int, List[RefusedHost]]:
    """What the log of the relay says was refused.

    Parameters
    ----------
    entries
        The entries, as `relay.read_log` gives them.
    allow, reads_github
        ``network.allow``, and whether read-only GitHub is in force.

    Returns
    -------
    :
        How many requests read-only GitHub refused, and the targets that
        are not on the list, sorted by name.
    """
    from . import ghread as G
    from . import presets as PR
    from . import relay as R

    intercepted = {f"{h}:443" for h in G.INTERCEPTED}
    read_only = sum(1 for e in entries if e.get("target") in intercepted and e.get("status") == 403
                    and e.get("reason") != R.NOT_LISTED)
    targets: Dict[str, set] = {}
    for e in entries:
        if e.get("reason") != R.NOT_LISTED or not isinstance(e.get("target"), str):
            continue        # only "not on the list": allowing anything else changes nothing
        try:
            target = R.check_entry(e["target"])
        except ValueError:
            continue
        targets.setdefault(target, set()).add(str(e.get("folder", "")))
    out: List[RefusedHost] = []
    for target in sorted(targets):
        said, preset = PR.describe(target, allow)
        host, github = target.rpartition(":")[0], False
        if reads_github and target not in allow and target not in PR.NOT_NEEDED:
            if G.family(host):
                said, preset = ("GitHub: read with github.read, and may not be on the list while it is on", None)
            elif host in G.INTERCEPTED:
                said, preset = "GitHub: read with github.read, and need not be on the list while it is on", None
            elif host in G.EXEMPT:
                said, preset = "a download host of GitHub: may be on the list by itself with github.read on", None
        elif target in PR.GITHUB_HOSTS:
            said, github = "GitHub: can be read without being on the list", True
        out.append(RefusedHost(target, said, preset, github, targets[target]))
    return read_only, out


def _net_summary(entries: Sequence[dict]) -> List[str]:
    """One line per refused target, by name, with what walls knows about it.

    Returns the presets that would open something that was refused.

    The targets were chosen in a box.  They are sorted by name, shown whole,
    and a command is named for a preset only, never for a host: a box cannot
    put its own choice in front of the owner as something to approve.

    For the hosts of GitHub that ``github.read`` covers, that setting is
    named.
    """
    from . import ghread as G
    from . import presets as PR

    _network, allow = _net_state()
    read_only, hosts = refused_hosts(entries, allow, G.in_force(_cfg(os.getcwd())))
    if read_only:
        click.echo(f"Read-only GitHub (github.read) refused {read_only} request(s) as well. They are not below: "
                   "'walls net log' shows them with path and reason.")
    if not hosts:
        click.echo("Nothing was refused for not being on the list.")
        return []
    click.echo("Refused because it is not on the list. Claude can be misled by text it reads (a web page, a "
               "README, a package): before you allow a site it asks for, check that you know the site and "
               "why the work needs it.")
    for h in hosts:
        # the box that installs runs programs from the box home, which any box may have left there:
        # only for a host walls knows does "the installer asked" say anything
        by_install = all(P.is_admin_dir(w) for w in h.folders) and (h.preset or h.target in PR.NOT_NEEDED)
        click.echo(f"  {_shown(h.target)}  {h.said}" + (" (see below)" if h.github else "")
                   + ("  [asked for while installing or updating Claude Code]" if by_install else ""))
    offered = list(dict.fromkeys(h.preset for h in hosts if h.preset))
    for name in offered:
        click.echo(f"To allow the preset '{name}': walls net allow {name}    ('walls net list --presets' "
                   "shows what it opens)")
    if any(h.github for h in hosts):
        click.echo("To let boxes read public repositories on GitHub, without a login and without being able to "
                   "upload: walls config set github.read public    (or the screen GitHub in 'walls permissions')")
    if any(h.unknown for h in hosts):
        # fixed words: never a command that holds a name a box chose
        click.echo("A host walls does not know: if you recognise the site and it is spelled right, "
                   "'walls net allow HOST' adds it. A site often uses several hosts: expect to allow, start "
                   "Claude again and look here two or three times.\n"
                   "R packages need no new host: they install with conda (r-NAME, bioconductor-NAME).")
    click.echo("Run 'walls net ...' in a terminal outside the box.")
    return offered


@walls.command("permissions")
@click.option("--numbers", is_flag=True,
              help="Numbered questions instead of arrow keys (used by itself where there is no terminal).")
def permissions_command(numbers: bool) -> None:
    """Change what a box is permitted, in lists to move in and tick.

    Network, folders, Slurm jobs, variables and the keyring, each as a
    short list that shows what holds now: (x) for the one of several that
    counts, [x] for what is on. The arrow keys move, Enter chooses, the
    right arrow opens a list, the left arrow goes back and q quits. Every
    change is for the current folder and is made by the walls command
    that does it, which is shown, so it can be typed again later. A
    change that weakens the wall is asked for first.
    """
    from . import menu

    menu.main(numbers=numbers)


@slurm_group.command("prune")
@click.option("--days", type=click.IntRange(min=0), default=None,
              help="Remove records of jobs submitted longer ago than this (default: slurm.keep_days).")
def slurm_prune(days: Optional[int]) -> None:
    """Remove the records of old finished jobs.

    A record holds the job's script, environment and Slurm's own messages
    about it (what 'walls-job-log' shows). Records of pending and running
    jobs are never removed. Of a job that is over, the values of its
    environment are removed at once and only the names are kept. walls also
    does both each time a box with Slurm access starts.
    """
    from . import broker as B

    cfg = _cfg()
    try:
        tools, run = B.host_slurm(cfg)
    except LaunchError as exc:
        _fail(str(exc))
    with _ledger_lock():
        live = B.host_live_jobs(tools, run)
        if live is None:
            _fail("could not list your jobs with squeue, so nothing was removed")
        removed = B.prune(B.ledger_root(), {j.job_id for j in live},
                          cfg["slurm"]["keep_days"] if days is None else days,
                          numbers={j.number for j in live if j.ours})   # of this ledger only
    click.echo(f"Removed {removed} job record(s).")


# --------------------------------------------------------------------------
# push
# --------------------------------------------------------------------------

@walls.command("push")
@click.argument("branch", required=False)
@click.argument("commit", required=False)
@click.option("--tag", "tags", metavar="NAME", multiple=True,
              help="Push this tag, after BRANCH if one is given. Can be repeated.")
@click.option("--setup", "setup_url", metavar="URL",
              help="Make the push clone for this folder, pushing to the repository at URL. Needed once. "
                   "Given again with another URL, it changes where the folder pushes to, after a question.")
@click.option("--submodule", "submodule", metavar="PATH",
              help="With --setup: URL is where the commits of the submodule at PATH are pushed. "
                   "Needed once for each submodule whose commits are yours to push.")
@click.option("--submodule-branch", "submodule_branch", metavar="NAME",
              help="With --setup and --submodule: the branch of the submodule's repository that is moved to "
                   "its commit (default: the default branch of that repository).")
@click.option("--folder", metavar="DIR", default=".", help="The walled folder (default: the current folder).")
@click.option("--yes", "-y", is_flag=True, help="Push without asking.")
def push_command(branch: Optional[str], commit: Optional[str], tags: Tuple[str, ...], setup_url: Optional[str],
                 submodule: Optional[str], submodule_branch: Optional[str], folder: str, yes: bool) -> None:
    """Push a branch or tag of a walled repository, from outside it.

    A box can write .git/config and .git/hooks of the repository in the
    walled folder, and git on the host would run what they name. This command
    never runs git there. It copies BRANCH into a separate clone that no box
    can write (under ~/.walls/push), shows the commits and files that would be
    pushed, asks, and pushes from that clone.

    With COMMIT, a hash or its first characters as the session in the box
    reported it, nothing is pushed unless BRANCH is at that commit.

    Run 'walls push --setup URL' once per folder; URL is the repository to
    push to, for example git@github.com:you/project.git. Without BRANCH the
    command shows where this folder pushes to. To push somewhere else from
    then on, run 'walls push --setup NEW-URL': it names the old address and
    asks before it changes it.

    Tags: 'walls push --tag v1.0' pushes a tag whose commit is on the remote
    already, 'walls push BRANCH --tag v1.0' the branch and then the tag. A
    tag the remote has is never moved.

    Submodules: the commit BRANCH records for a submodule is pushed along,
    before BRANCH, once you have said where to:
    'walls push --setup URL --submodule PATH', in the top folder of the
    repository. The address in .gitmodules is not used, since a box can
    write that file. A submodule without such a setup is left as it is and
    named when BRANCH moves it.
    """
    from . import push as U

    try:
        U.check_git()
        if (submodule or submodule_branch) and not setup_url:
            _fail("--submodule goes with --setup URL: walls push --setup URL --submodule PATH")
        if submodule_branch and not submodule:
            _fail("--submodule-branch goes with --submodule PATH")
        if setup_url and submodule:
            clone = _push_setup(lambda change: U.setup_submodule(folder, submodule, setup_url, submodule_branch,
                                                                 change), yes)
            click.echo(f"Push clone of submodule {U.printable(submodule)}: {clone}\n"
                       f"  pushes to: {U.printable(setup_url)}, branch {U.submodule_branch(clone)}")
        elif setup_url:
            clone = _push_setup(lambda change: U.setup(folder, setup_url, change), yes)
            click.echo(f"Push clone: {clone}\n  pushes to: {U.printable(setup_url)}")
        if not branch and not tags:
            if not setup_url:
                info = U.status(folder)
                if not info:
                    _fail("no push clone for this folder yet; run 'walls push --setup URL'")
                click.echo(f"Push clone: {info['clone']}\n  pushes to: {U.printable(info['url'])}")
                for sub in U.submodules(folder):
                    click.echo(f"Submodule {U.printable(sub['path'])}: {sub['clone']}\n"
                               f"  pushes to: {U.printable(sub['url'])}"
                               + (f", branch {sub['branch']}" if sub["branch"] else ""))
            return
        what = U.review(folder, branch, commit) if branch else None
        marks = [U.review_tag(folder, name, what) for name in dict.fromkeys(tags)]
        new_tags = [t for t in marks if not t.on_remote]
        for t in marks:
            if t.on_remote:
                click.echo(f"Tag {t.name} is already on {U.printable(t.url)}.")
        if what is None or what.nothing_to_push:
            if what is not None:
                click.echo(f"{branch} is already at {what.tip[:12]} on {U.printable(what.url)}; nothing to push.")
                _push_left_out(what)
            _push_tags(folder, new_tags, yes)
            return
        if what.up_to_date:
            click.echo(f"{branch} is already at {what.tip[:12]} on {U.printable(what.url)}.")
        else:
            new = "" if what.remote_tip else " (a new branch there)"
            click.echo(f"{branch} at {what.tip[:12]}, to {U.printable(what.url)}{new}")
            _push_show(what)
        for sub in what.submodules:
            new = "" if sub.remote_tip else " (a new branch there)"
            click.echo(f"Submodule {U.printable(sub.path)} at {sub.tip[:12]}, to {U.printable(sub.url)}, "
                       f"branch {sub.branch}{new}")
            _push_show(sub, "  ")
        _push_left_out(what)
        parts = ([] if what.up_to_date else [branch]) + (
            [f"{len(what.submodules)} submodule(s)"] if what.submodules else []) + [f"tag {t.name}" for t in new_tags]
        for t in new_tags:
            _push_show_tag(t)
        if not yes and not click.confirm(f"Push {' and '.join(parts)}?", default=False):
            click.echo("Not pushed.")
            return
        U.push(folder, what)
        for t in new_tags:
            U.push_tag(folder, t)
    except U.PushError as exc:
        _fail(str(exc))


@walls.command("fetch")
@click.argument("branch", required=False)
@click.option("--all", "every", is_flag=True,
              help="Every branch of the repository instead of one: those that are at a commit the folder lacks.")
@click.option("--complete", is_flag=True, help="Also run the git commands in a box, instead of printing them.")
@click.option("--folder", metavar="DIR", default=".", help="The walled folder (default: the current folder).")
def fetch_command(branch: Optional[str], every: bool, complete: bool, folder: str) -> None:
    """Bring BRANCH of the remote to a walled repository.

    A box can write .git/config and .git/hooks of the repository in the
    walled folder, and 'git fetch' or 'git pull' on the host would run what
    they name. This command never runs git there. The push clone of the
    folder (under ~/.walls/push, see 'walls push --setup') fetches from the
    repository with your own keys and login, and the commits the folder's
    BRANCH lacks are written to the file walls-fetch.bundle in the top of
    the folder. git in the box then fetches from that file: the box needs
    neither the network nor a login, also for a private repository.

    Without BRANCH it is the default branch of the repository. The command
    prints the line to run in the box. Submodules are not brought along.

    With --all, every branch of the repository that is at a commit the
    folder does not have goes into the file, and the line for the box
    brings them all in as origin/NAME. Tags are not brought along.

    With --complete, walls runs git in a box of the folder, without network,
    and removes the file. BRANCH is merged if it is the branch checked out;
    if another one is, the commits are only brought in as origin/BRANCH. On
    a cluster front end this is done in a short Slurm job.
    """
    from . import push as U

    if every and branch:
        _fail("--all is every branch: leave out BRANCH, or leave out --all")
    try:
        U.check_git()
        got = U.fetch_all(folder) if every else U.fetch(folder, branch)
    except U.PushError as exc:
        _fail(str(exc))
    if every:
        if got.path is None:
            click.echo(f"The folder has all the branches of {U.printable(got.url)}. Nothing was written.")
            return
        names = ", ".join(U.printable(name) for name in got.branches[:20]) + (
            f" and {len(got.branches) - 20} more" if len(got.branches) > 20 else "")
        click.echo(f"{len(got.branches)} branch(es) of {U.printable(got.url)} with {got.commits} commit(s) the "
                   f"folder does not have: {names}")
        if complete:
            sys.exit(_fetch_complete(folder, "", ""))
        click.echo(f"Written: {got.path}\n"
                   "In the box, in the top folder of the repository:\n"
                   f"    git fetch {U.BUNDLE} '+refs/remotes/origin/*:refs/remotes/origin/*' && rm {U.BUNDLE}\n"
                   "(That brings them in as origin/NAME; then merge what you need, for example: "
                   "git merge origin/main)")
        return
    where = f"{got.branch} of {U.printable(got.url)} is at {got.remote_tip[:12]}"
    if got.path is None:
        click.echo(f"{where}: the folder's {got.branch} has all of it. Nothing was written.")
        return
    ref = f"refs/remotes/origin/{got.branch}"
    click.echo(f"{where}: {got.commits} commit(s) "
               + (f"the folder's {got.branch} does not have." if got.have else
                  f"(the folder has no branch {got.branch}, so all of its history)."))
    if complete:
        sys.exit(_fetch_complete(folder, got.branch, got.remote_tip))
    click.echo(f"Written: {got.path}\n"
               "In the box, in the top folder of the repository:\n"
               f"    git fetch {U.BUNDLE} +{ref}:{ref} && "
               + (f"git merge origin/{got.branch}" if got.have else f"git checkout -b {got.branch} origin/{got.branch}")
               + f" && rm {U.BUNDLE}\n"
               f"(The first part brings the commits in as origin/{got.branch}; merge, or rebase, as you would "
               "after a fetch.)")


def _fetch_complete(folder: str, branch: str, tip: str) -> int:
    """Bring the file `walls fetch` wrote into the repository of *folder*, with git in a box; git's exit code."""
    from . import complete as F
    from . import push as U

    key = C.folder_key(folder)
    cfg = _cfg(key)
    again = (f"The file {os.path.join(key, U.BUNDLE)} was written, and may still be there. 'walls fetch' without "
             "--complete prints the commands to run in a box yourself.")
    try:
        if F.needs_job(cfg):
            click.echo("This host starts no box with a process list of its own, so git runs in a short Slurm job.")
            rc = F.in_job(key, branch, tip)
        else:
            rc = F.in_box(cfg, key, U.BUNDLE, branch, tip, _git_identity(cfg, Path(key)).text)
    except (LaunchError, hostenv.HostProgramError) as exc:
        _fail(f"{exc}\n{again}")
    if rc != 0 and os.path.lexists(os.path.join(key, U.BUNDLE)):
        click.echo(again, err=True)
    return rc


@walls.command("fetch-complete", hidden=True)
@click.option("--folder", required=True)
@click.option("--branch", default="")
@click.option("--tip", default="")
def fetch_complete_command(folder: str, branch: str, tip: str) -> None:
    """Finish 'walls fetch --complete' in a Slurm job (the job itself calls this)."""
    from . import complete as F
    from . import push as U

    cfg = _cfg(folder)
    try:
        sys.exit(F.in_box(cfg, folder, U.BUNDLE, branch, tip, _git_identity(cfg, Path(folder)).text))
    except LaunchError as exc:
        _fail(str(exc))


def _push_setup(make: Callable[[bool], Path], yes: bool) -> Path:
    """Set up a push clone with *make*; if it pushes elsewhere already, ask and change it.

    *make* takes whether to change the address of a push clone that is there.
    """
    from . import push as U

    try:
        return make(False)
    except U.OtherRemote as exc:
        click.echo(f"This pushes to {U.printable(exc.current)} now ({exc.clone}).")
        if not yes and not click.confirm(f"Push to {U.printable(exc.wanted)} instead from now on?", default=False):
            _fail("Not changed.")
        return make(True)


def _push_show(what: "Any", indent: str = "") -> None:
    """Print the commits and files one push would send (a `walls.push.Review`)."""
    from . import push as U

    click.echo(f"{indent}{len(what.commits)} commit(s) not on the remote:")
    for c in what.commits:
        click.echo(f"{indent}  {c.short} {c.subject} ({c.author}, {c.date})")
    if what.stat:
        click.echo(indent + what.stat + ":")
    for name in what.files[:U.FILES_SHOWN]:
        click.echo(f"{indent}  {U.printable(name)}")
    if len(what.files) > U.FILES_SHOWN:
        click.echo(f"{indent}  and {len(what.files) - U.FILES_SHOWN} more")
    if what.sensitive:
        click.secho(indent + "Look at these first: files that git, GitHub, an editor or a tool acts on by itself"
                    + ("" if what.remote_tip else " (in the whole branch: it is new on the remote)") + ":", fg="yellow")
        for name in what.sensitive:
            click.secho(f"{indent}  {U.printable(name)}", fg="yellow")
    click.echo(f"{indent}(all changes: git --git-dir={what.clone} log -p {what.tip[:12]} --not --remotes=origin)")


def _push_show_tag(tag: "Any") -> None:
    """Print what one new tag is (a `walls.push.Tag`)."""
    from . import push as U

    c = tag.commit
    click.echo(f"Tag {tag.name}, to {U.printable(tag.url)} (new there)\n"
               f"  at {c.short} {c.subject} ({c.author}, {c.date})")
    if tag.tagger or tag.message:
        click.echo(f"  by {tag.tagger or 'nobody named'}, with the message:")
        for line in tag.message[:U.TAG_LINES_SHOWN]:
            click.echo(f"    {line}".rstrip())
        if len(tag.message) > U.TAG_LINES_SHOWN:
            click.echo(f"    and {len(tag.message) - U.TAG_LINES_SHOWN} more line(s)")
    if tag.automation:
        click.echo("  A new tag can start what these files say, such as publishing a release:")
        for name in tag.automation:
            click.echo(f"    {U.printable(name)}")


def _push_tags(folder: str, tags: "List[Any]", yes: bool) -> None:
    """Show the new *tags*, ask, and push them."""
    from . import push as U

    if not tags:
        return
    for t in tags:
        _push_show_tag(t)
    if not yes and not click.confirm(f"Push {' and '.join(f'tag {t.name}' for t in tags)}?", default=False):
        click.echo("Not pushed.")
        return
    for t in tags:
        U.push_tag(folder, t)


def _push_left_out(what: "Any") -> None:
    """Name the submodules the new commits move whose own commits walls does not push."""
    from . import push as U

    for path, commit in what.left_out:
        click.echo(f"Submodule {U.printable(path)} is moved to {commit[:12]}. walls has no push clone for it, so "
                   "that commit is not pushed with the branch. If it is yours to push:\n"
                   f"  walls push --setup URL --submodule {shlex.quote(U.printable(path))}")


# --------------------------------------------------------------------------
# setup / check / claude
# --------------------------------------------------------------------------

_PRIVATE_PID_OPTION = click.option(
    "--private-pid/--no-private-pid", default=None,
    help="Override apptainer.private_pid for the box this command runs in.")


def _admin_cfg(private_pid: Optional[bool]) -> C.Config:
    """The configuration for a command that runs its own box, for Claude Code in a box home.

    That is the home of the current folder's boxes, and the folder's
    settings.  Refused in a folder in which walls starts no box (your home
    folder, for example): there is no home to install into.
    """
    here = os.getcwd()
    cfg = _cfg(here)
    try:
        check_writable(Path(os.path.realpath(here)), cfg,
                       Path(os.path.realpath(os.environ.get("HOME") or os.path.expanduser("~"))), "walled folder")
        why = mount_problem(here, cfg)
    except LaunchError as exc:
        why = str(exc)
    if why:
        _fail("Claude Code is installed for one folder at a time, into the box home of that folder. walls "
              f"starts no box in this folder ({why}). Run the command in the folder you start Claude in.")
    if private_pid is not None:
        cfg["apptainer"]["private_pid"] = private_pid
    return cfg


def _fail_box(exc: LaunchError, command: str) -> None:
    """Fail with *exc*, naming *command* where the advice names ``walls run``."""
    msg = str(exc)
    if msg in (NO_PRIVATE_PID, NO_PRIVATE_PID_RELAY, RELAY_SHARED_PID):
        msg = (msg.replace("'srun --pty walls run'", f"'srun --pty {command}'")
                  .replace("'walls run --no-private-pid'", f"'{command} --no-private-pid'"))
    _fail(msg)


def _setup_pull(cfg: C.Config, yes: bool) -> None:
    """Offer to pull ``image.source``, for a setup whose default image is missing.

    The pulled image becomes the global default if the configured default
    image is a different one.  Nothing is offered if ``image.source`` was
    pulled before and the default merely points elsewhere.
    """
    src, name = cfg["image"]["source"], cfg["image"]["source_name"]
    target = I.image_path(cfg, name)
    if target.exists():
        return
    have = [n for n, _, _ in I.list_images(cfg)]
    if have:
        click.echo(f"The default image {I.image_path(cfg, None)} is missing (images you have: {', '.join(have)}).")
    else:
        click.echo("No image has been pulled yet.")
    if not (yes or click.confirm(f"Pull {src} to {target}?", default=True)):
        return
    try:
        cmd = I.pull_command(cfg, src, name)
    except LaunchError as exc:
        _fail(str(exc))
    click.echo("$ " + " ".join(cmd))
    if _image_run(cfg, cmd) != 0:
        _fail("image pull failed. The image comes over the network, which may work at a second try: run "
              "'walls setup' again")
    if target != I.image_path(cfg, None):
        raw = _load_raw()
        C.set_value(raw, "image.default", name, None)
        C.save_raw(raw)
        click.echo(f"default image: {name}")


#: ``walls setup --network``: what each choice puts on the list (the presets), or None for no limits.
_NETWORK_CHOICES: Dict[str, Optional[tuple]] = {"own": ("claude",), "packages": ("claude", "python", "conda"),
                                                "all": None}


def _at_terminal() -> bool:
    """A person can be asked: standard input and output are a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _setup_alias(flag: Optional[bool], yes: bool) -> bool:
    """Offer the shell function ``claude``, which starts Claude Code in a box as a Slurm job; whether it is there.

    It goes into ``~/.bashrc`` after a yes at a terminal (the default is
    no), and without a question with ``--yes`` or ``--alias``.  Lines of
    walls' own that are there with other content, which a person may have
    changed, are replaced only after a yes or with ``--alias``.  An alias
    ``claude`` of the person's own is never touched.
    """
    from . import shellalias as A

    if flag is False or os.environ.get("WALLS_BOX"):
        return False
    if not A.available():
        if flag:
            click.echo("The function 'claude' was not added: there is no srun here, so no Slurm job to start it in.")
        return False
    asked = flag is None and not yes and _at_terminal()
    if flag is None and not yes and not asked:
        return False                       # nobody to ask, and nothing said: the shell's file is left alone
    wanted = A.block()
    path = A.rcfile()
    if path is None:
        click.echo("\nTo start Claude Code in a box by typing 'claude', put these lines into the file your shell "
                   "reads when it starts (walls writes them itself only for bash):\n\n" + wanted)
        return False
    try:
        now = A.state(path, wanted)
        if now == "alias":
            click.echo(f"\n{path} has an alias 'claude' of your own, which is used before a function: left as it is.")
            return False
        if now == "same":
            return True
        if now == "other" and not flag and not asked:
            click.echo(f"\n{path} has walls' function 'claude' with other lines than this version writes: left "
                       "as it is. 'walls setup --alias' writes it anew.")
            return True
        if asked:
            click.echo("\nwalls can add a function 'claude' to your shell, so that typing 'claude' on the front end "
                       "starts Claude Code\nin a box, as a Slurm job of its own. After that 'claude' no longer "
                       "starts a Claude Code installed outside\nwalls ('command claude' still does). "
                       + ("The lines in the file now differ from these (you may have changed them):"
                          if now == "other" else "These lines would be added:") + "\n\n" + wanted)
            if not click.confirm(f"Replace the lines in {path}?" if now == "other" else f"Add them to {path}?",
                                 default=False):
                click.echo("Not added. To add it later: walls setup --alias")
                return now == "other"
            while True:
                time = click.prompt("Longest time of the job Claude runs in", default=A.TIME).strip()
                memory = click.prompt("Memory of the job", default=A.MEMORY).strip()
                account = click.prompt("Slurm account to charge (Enter: your default account)", default="",
                                       show_default=False).strip()
                try:
                    wanted = A.block(time, memory, account)
                    break
                except A.AliasError as exc:
                    click.echo(f"{exc} Once more:")
        A.write(path, wanted)
    except A.AliasError as exc:
        click.echo(f"\nThe function 'claude' was not added: {exc}")
        return False
    click.echo(f"added the function 'claude' to {path}: in a new shell (or after 'source {path}') typing "
               "'claude' starts Claude Code in a box, as a Slurm job.")
    return True


def _setup_git_guard(flag: Optional[bool], yes: bool) -> bool:
    """Offer the shell function ``git``, which guards walled repositories on the host; whether it is there.

    As with the function ``claude``: into ``~/.bashrc`` after a yes at a
    terminal (the default is no), without a question with ``--yes`` or
    ``--git-guard``.  Lines of walls' own that differ are replaced only
    after a yes or with ``--git-guard``; an alias ``git`` of the person's
    own is never touched.
    """
    from . import shellalias as A

    if flag is False or not A.guard_available():
        return False
    asked = flag is None and not yes and _at_terminal()
    if flag is None and not yes and not asked:
        return False                       # nobody to ask, and nothing said: the shell's file is left alone
    wanted = A.git_block()
    path = A.rcfile()
    if path is None:
        click.echo("\nTo have git refuse what would run a box's settings and hooks in a walled repository, put the "
                   "lines that 'walls setup --git-guard' writes for bash into the file your shell reads (walls "
                   "writes them itself only for bash).")
        return False
    try:
        now = A.state(path, wanted, "git")
        if now == "alias":
            click.echo(f"\n{path} has an alias 'git' of your own, which is used before a function: left as it is.")
            return False
        if now == "same":
            return True
        if now == "other" and not flag and not asked:
            click.echo(f"\n{path} has walls' function 'git' with other lines than this version writes: left "
                       "as it is. 'walls setup --git-guard' writes it anew.")
            return True
        if asked:
            click.echo("\nA box can write .git/config and .git/hooks of a repository in its folder, and git on this "
                       "host runs what they\nname. walls can add a function 'git' to your shell that, in such a "
                       "repository, refuses the commands that\nwould do so (pull, fetch, push, commit, checkout "
                       "and the like) and names 'walls push' and 'walls fetch'.\nstatus, log, diff, show, blame and "
                       "branch still work there. Elsewhere git is as before; 'command git'\ngoes past it. "
                       "It is a help against a slip, not a wall."
                       + (" The lines in the file now differ from this version's." if now == "other" else ""))
            if not click.confirm(f"Replace the lines in {path}?" if now == "other" else f"Add it to {path}?",
                                 default=False):
                click.echo("Not added. To add it later: walls setup --git-guard")
                return now == "other"
        A.write(path, wanted)
    except A.AliasError as exc:
        click.echo(f"\nThe function 'git' was not added: {exc}")
        return False
    click.echo(f"added the function 'git' to {path}: in a new shell (or after 'source {path}') git refuses, in a "
               "repository a box can write, what would run the box's settings and hooks.")
    return True


def _claude_for_this_folder(cfg: C.Config, command: Sequence[str], private_pid: Optional[bool]) -> None:
    """Before `claude` is started in a box whose home has no Claude Code: offer to install it there.

    Asked at a terminal only; elsewhere, and when the answer is no, it is
    said and the box is started all the same (the image or a folder of the
    host's PATH may hold a `claude` of its own).
    """
    if not command or os.path.basename(command[0]) != "claude" or P.claude_installed(cfg):
        return
    home = C.expand(cfg["paths"]["home"])
    what = f"Claude Code is not installed in the box home of this folder ({home})."
    if not _at_terminal():
        click.echo(f"walls: note: {what} To install it: 'walls claude install' in this folder, at a terminal.",
                   err=True)
        return
    if not click.confirm(f"{what} Install it now?", default=True):
        return
    try:
        admin = _admin_cfg(private_pid)
        rc = _install_claude(admin, _network_for_download(admin, False, "walls claude install"))
    except LaunchError as exc:
        _fail_box(exc, "walls claude install")
    if rc != 0:
        _fail("Claude Code installation failed")


def _network_unset(raw: C.Config) -> bool:
    """Nobody chose ``apptainer.network``: boxes have the whole network because it is the old default."""
    return "network" not in raw.get("apptainer", {})


def _own_process_list(cfg: C.Config, private_pid: Optional[bool]) -> str:
    """Why a box with a limited network cannot start here and where it can, or "" when it can."""
    if private_pid is False or not cfg["apptainer"]["private_pid"]:
        return ("Setup with a limited network must run without --no-private-pid, on a compute node. Run:\n"
                "    srun --pty walls setup\n"
                "(A box with a limited network needs a process list of its own; with --no-private-pid, or "
                "apptainer.private_pid false, it would share the host's.)")
    if private_pid_supported() is False:
        return ("Setup must run on a compute node, not on the front end. Run:\n"
                "    srun --pty walls setup\n"
                "(This host cannot give a box with a limited network what it needs: a process list of "
                "its own.)")
    return ""


def _setup_network(new: bool, flag: Optional[str], yes: bool, ask: bool = True) -> None:
    """Choose how much of the network boxes may use, when that was never chosen (or *flag* says it).

    A new setup is limited by default.  One made by an earlier walls
    version is asked too, with "keep it as it is" as the default, and is
    not changed without a person or a flag.
    """
    from . import presets as PR

    raw = _load_raw()
    unset = _network_unset(raw)
    choice = flag
    if choice is None and not unset:
        return
    if choice is None and _at_terminal() and not yes and ask:
        click.echo("\nHow much of the network may Claude use in a box?\n"
                   "  1. Only Anthropic's service, which Claude needs to work. No packages, no web pages.\n"
                   "  2. Also Python and conda packages (PyPI, conda-forge, bioconda). Still no web pages, "
                   "no GitHub.\n"
                   + ("  3. No limits: Claude reaches everything you reach from this machine, also programs of "
                      "yours\n     that listen on it (a Jupyter server, for example). This is how it is now.\n"
                      "With 1 or 2, start walls on a compute node from then on (srun --pty walls run)."
                      if not new else ""))
        valid = ["1", "2"] + ([] if new else ["3"])
        answer = click.prompt("Choose", type=click.Choice(valid), default="2" if new else "3", show_choices=True)
        choice = {"1": "own", "2": "packages", "3": "all"}[answer]
    if choice is None and new:
        choice = "packages"
    if choice is None:
        click.echo("\nThe network of boxes was never chosen: Claude reaches everything you reach from this "
                   "machine. Left as it is."
                   + (" To limit it: 'walls setup' at a terminal asks, or 'walls setup --network packages'."
                      if ask else " To limit it, run setup on a compute node."))
        return
    wanted = _NETWORK_CHOICES[choice]
    if wanted is None:
        _edit(C.set_value, None, "apptainer.network", "host")
        click.echo("network: no limits (apptainer.network = host). To limit it later: walls setup --network packages")
        return
    have = PR.normal(C.effective(raw)["network"]["allow"])
    adding = [e for name in wanted for e in PR.PRESETS[name].entries if e not in have]
    adding = list(dict.fromkeys(adding))
    _edit(C.set_value, None, "apptainer.network", "relay")
    if adding:
        _edit(C.add_values, None, "network.allow", adding)
    others = [e for e in have if not any(e in PR.PRESETS[name].entries for name in wanted)]
    click.echo("Network: Claude reaches only " + ", ".join(PR.PRESETS[name].label for name in wanted)
               + (_shown(", and what was on the list before: " + ", ".join(others)) if others else "")
               + ".\n  Jobs that Claude submits to Slurm get no network.")
    if not all(e in have for e in PR.GITHUB_SENDS) and C.effective(raw)["github"]["read"] == "off":
        click.echo("\nGitHub is not included. Claude can be allowed to read from it, without being able to upload:\n"
                   "    walls config set github.read public --global    (public repositories, no login)\n"
                   "or in 'walls permissions', on the screen GitHub, where your own repositories can be chosen too.\n"
                   "To publish your work: 'walls push', run outside the box.")


@walls.command()
@click.option("--yes", "-y", is_flag=True,
              help="Do not ask before pulling the image, and add the shell functions 'claude' and 'git' to "
                   "~/.bashrc without asking.")
@click.option("--no-image", is_flag=True, help="Skip pulling an image.")
@click.option("--no-claude", is_flag=True, help="Do not say how Claude Code is installed.")
@click.option("--network", "network", type=click.Choice(list(_NETWORK_CHOICES)), default=None,
              help="How much of the network boxes may use, without being asked: own (Claude's own service only), "
                   "packages (also download Python and conda packages) or all (no limits).")
@click.option("--alias/--no-alias", "alias", default=None,
              help="Add the shell function 'claude' to ~/.bashrc (it starts Claude Code in a box as a Slurm job), "
                   "or leave the file alone, without being asked. --alias also writes it anew.")
@click.option("--git-guard/--no-git-guard", "git_guard", default=None,
              help="Add the shell function 'git' to ~/.bashrc (in a repository a box can write it refuses the git "
                   "commands that would run the box's settings and hooks), or leave the file alone, without "
                   "being asked. --git-guard also writes it anew.")
@_PRIVATE_PID_OPTION
def setup(yes: bool, no_image: bool, no_claude: bool, network: Optional[str], alias: Optional[bool],
          git_guard: Optional[bool], private_pid: Optional[bool]) -> None:
    """One-time setup: folders, settings, network, image, Claude.

    Everything is kept in ~/.walls (or $WALLS_HOME).

    Setup asks how much of the network Claude may use, when that was never
    chosen. Without a terminal or with --yes, a new setup gets 'packages'
    and an earlier one is left as it is; --network says it outright.
    Change it later with 'walls net allow' and 'walls net remove'.

    The boxes of each folder have a home folder of their own, and Claude
    Code is installed and logged in for each folder at its first start
    there.

    On a host with Slurm, setup offers to add a shell function 'claude' to
    ~/.bashrc: typing 'claude' then starts Claude Code in a box, as a
    Slurm job of its own. At a terminal it asks first (Enter: no), and
    then for the job's time, memory and account; with --yes or --alias it
    is added without a question, with 7 days and 8G; --no-alias leaves
    the file alone.

    Setup also offers a shell function 'git' for ~/.bashrc. A box can
    write .git/config and .git/hooks of a repository in its folder, and
    git on the host runs what they name. In such a repository the
    function refuses the commands that would (pull, fetch, push, commit,
    checkout and the like) and names 'walls push' and 'walls fetch';
    status, log, diff, show, blame and branch are run with hooks and the
    like switched off. 'command git' goes past it. It is a help against
    a slip and no wall: it is there in interactive bash only. Asked at a
    terminal (Enter: no), added without a question with --yes or
    --git-guard; --no-git-guard leaves the file alone.
    """
    raw = _load_raw()
    cfg = C.effective(raw)
    new = not C.config_path().exists()
    unset = _network_unset(raw)
    limited = network in ("own", "packages") or (
        network is None and (new or unset or cfg["apptainer"]["network"] == "relay"))
    own_list = _own_process_list(cfg, private_pid)
    if own_list and limited:
        # said before anything is asked or written: with a limited network no box starts on this host
        if new or network:
            _fail(own_list + "\nNothing was set up."
                  + (" Not on a cluster at all? See 'walls setup --help', option --network."
                     if new and not network else ""))
        click.echo(own_list)
    for p in P.ensure_dirs(cfg):
        click.echo(f"created {p}")
    # the network first, the file after: a setup that is left at the question is still a new one next time
    _setup_network(new, network, yes, ask=not own_list)
    if new:
        raw = _load_raw()
        raw.setdefault("image", {}).setdefault("default", cfg["image"]["default"])
        C.save_raw(raw)
        click.echo(f"created {C.config_path()}")
    cfg = C.effective(_load_raw())
    typed = _setup_alias(alias, yes)
    _setup_git_guard(git_guard, yes)

    if not no_image and not I.image_path(cfg, None).exists():
        _setup_pull(cfg, yes)
        cfg = C.effective(_load_raw())  # the pull may have changed the default image
    img = I.image_path(cfg, None)
    if not img.exists():
        click.echo(f"The default image {img} is missing: fetch it with 'walls image pull', or choose "
                   "another with 'walls image use NAME --global' (see 'walls image list').")

    if not no_claude:
        click.echo("Claude Code is installed for each folder at its first start there: 'walls run -- claude' in the "
                   "folder asks. (Or 'walls claude install' in the folder.)")
    start = "claude" if typed else ("srun --pty " if shutil.which("srun") else "") + "walls run -- claude"
    click.echo("\nDone.\n"
               f"Start Claude in a project:   cd your-project\n"
               f"                             {start}\n"
               "What Claude may reach, and what it was refused:   walls net list     walls net log --summary")


@walls.command()
def check() -> None:
    """Check the runtime, image, box home and current folder.

    The exit code is 1 when a check says FAIL, and 0 when all say ok or warn.
    """
    cfg = _cfg(Path.cwd())
    checks = P.run_checks(cfg, Path.cwd())
    from . import menu as M

    for line in _check_lines(checks, M._width() if sys.stdout.isatty() else None):
        click.echo(line)
    if any(check.ok is False for check in checks):
        sys.exit(1)


#: How the outcome of a check is shown: the word, and its colour on a terminal.
_OUTCOMES = {True: ("ok", {"fg": "green"}), None: ("warn", {"fg": "yellow"}), False: ("FAIL", {"fg": "red", "bold": True})}


def _check_lines(checks: "Sequence[P.Check]", width: Optional[int]) -> List[str]:
    """The lines ``walls check`` prints.

    Parameters
    ----------
    checks
        The checks, those of one group together.
    width
        The width of the terminal, or None when the output goes elsewhere:
        then every check is one line, for ``grep``, without colours.
    """
    from . import info as INFO

    styled = width is not None and not os.environ.get("NO_COLOR")

    def style(text: str, **how: Any) -> str:
        return click.style(text, **how) if styled else text

    lines: List[str] = []
    group = None
    for check in checks:
        if check.group != group:
            group = check.group
            lines += ([""] if lines else []) + [style(group, bold=True)]
        word, how = _OUTCOMES[check.ok]
        begin = f"  {word:<4} "
        if width is None:
            lines.append(begin + _shown(check.line))
            continue
        hang = " " * len(begin)
        said = INFO.folded(_shown(check.text), width, first=begin, rest=hang)
        said += [f"{hang}  {_shown(item)}" for item in check.items]
        said += INFO.folded(_shown(check.after), width, first=hang, rest=hang) if check.after else []
        lines.append("  " + style(word, **how) + said[0][2 + len(word):])
        lines += said[1:]
    count = {ok: sum(check.ok is ok for check in checks) for ok in _OUTCOMES}
    lines += ["", f"{count[True]} ok, {count[None]} to know about (warn), {count[False]} to fix (FAIL)"]
    return lines


def _told_what_was_refused(run: Callable[[], int], relayed: bool, command: str, cfg: Optional[C.Config] = None) -> int:
    """Run a download in a box; when it fails under the relay, say what the relay refused meanwhile."""
    from . import relay as R

    since = time.strftime("%Y-%m-%dT%H:%M:%S")
    rc = run()
    if rc != 0 and relayed:
        refused = _refused_since(since, C.folder_key(str(P.admin_dir(cfg if cfg is not None else _cfg()))))
        if refused:
            click.echo(_shown("It asked for hosts that are not on the list: " + ", ".join(refused)), err=True)
        click.echo("The hosts Claude Code is downloaded from may have changed since this version of walls: "
                   f"upgrade walls, or run '{command} --with-network' (this one box with the whole network).",
                   err=True)
    return rc


def _install_claude(cfg: C.Config, net: Optional[Dict[str, str]] = None) -> int:
    """Run the Claude Code installer in a box and say where it really installs.

    The installer reports box paths such as ``~/.local/bin/claude``.  Inside a
    box ``~`` is the box home folder, so the host location is printed before and
    after to keep that from reading as the user's own home.
    """
    claude_home = C.expand(cfg["paths"]["home"])
    click.echo(
        "Running the Claude Code installer inside a box. In its output, '~' is the box home,\n"
        f"which is {claude_home} on this machine, not your own home folder.\n"
    )
    net = net or {}

    def run() -> int:
        rc = P.install_claude(cfg, **net)
        if rc == 0 and not P.claude_installed(cfg):
            # the installer's own word is not enough: it also ends well when it was given nothing to run
            click.echo("The installer ended without an error, but Claude Code is not there.", err=True)
            rc = 1
        return rc

    rc = _told_what_was_refused(run, bool(net), "walls claude install", cfg)
    if rc == 0:
        click.echo(
            f"\nClaude Code is installed at {P.claude_binary(cfg)}\n"
            "(seen as ~/.local/bin/claude inside a box). Nothing was written to your own home folder."
        )
    return rc


@walls.group()
def claude() -> None:
    """Install or update Claude Code, or prepare a cloned folder."""


_WITH_NETWORK_OPTION = click.option(
    "--with-network", is_flag=True,
    help="With apptainer.network = none: run this one box with network. It runs programs from the box home.")


def _start_relay(cfg: C.Config, cwd: str, build: Callable[..., Launch], dry_run: bool) -> Dict[str, str]:
    """Start the network relay for a box about to be started; return its folders for the launch.

    The relay is a process of its own that ends when walls does (see
    `walls.relay`); its folder is removed when walls exits.  The folder is
    made outside everything the box gets mounted (the walled folder, the
    mounts of the configuration and of the command line, the folders of the
    host ``PATH``) and outside what any box can write: a box that could
    write it could replace the socket, and a job's box, which has the same
    mounts and no network, could find the socket in it.

    Raises
    ------
    LaunchError
        If the box would share the host's processes, its image is missing or
        has no perl for ``walls-net``, or the relay cannot be started.
    """
    import atexit

    from . import relay as R
    from .launch import IMAGE_MISSING, RELAY_SHARED_PID

    if not cfg["apptainer"]["private_pid"]:
        raise LaunchError(RELAY_SHARED_PID)
    if dry_run:
        return {"net_bin": "<relay folder>/bin", "net_run": "<relay folder>/run"}
    probe = build(relay=False, command=("true",), aliases=[], host_prompt="")     # what the box gets mounted
    from . import broker as B
    apptainer = shutil.which(probe.argv[0]) or probe.argv[0]
    if not probe.image.exists():                    # said here: without an image the look for perl fails too
        raise LaunchError(IMAGE_MISSING.format(probe.image))
    if not B.image_has_perl(apptainer, probe.image, env=probe.env()):
        raise LaunchError(f"apptainer.network is 'relay', but the image {probe.image} has no perl with the module "
                          "IO::Socket::UNIX, which the program that connects a box to the relay needs. Use an "
                          "image that has it.")
    places = [e.path for e in W.entries()]
    mounted = [str(probe.cwd), *probe.mounts, *probe.path_mounts]
    github = _github_settings(cfg, probe, apptainer)
    try:
        running = R.start(cfg.get("network", {}).get("allow", []), dict(os.environ),
                          avoid=[os.path.realpath(cwd), *map(os.path.realpath, mounted), *places],
                          log=R.log_path(), box_folder=C.folder_key(probe.cwd), github=github)
    except R.RelayError as exc:
        raise LaunchError(str(exc)) from None
    atexit.register(running.close)
    return {"net_bin": str(running.bin), "net_run": str(running.run)}


def _github_settings(cfg: C.Config, probe: Any, apptainer: str) -> Optional[Dict[str, Any]]:
    """What the relay needs for read-only GitHub (`walls.ghread.setup`), or None when it is off.

    The ``gh`` that gives the token, and its folder of settings, must lie
    where no box can write: the relay runs that ``gh`` outside any box.  The
    box must have a process namespace of its own, or it could read the
    relay's memory.

    Raises
    ------
    LaunchError
        With the reason.
    """
    from . import broker as B
    from . import ghread

    if not ghread.in_force(cfg):
        return None
    gh_cfg = cfg["github"]
    if gh_cfg["read"] == "public":          # no login: nothing to look up, and nothing in the relay's memory to keep
        return {"mode": "public"}
    environ = dict(os.environ)
    writable = [str(probe.cwd)] + [m for m, mode in probe.mounts.items() if mode == "rw"]
    try:
        source, checked = ghread.login_source(cfg, environ)
    except ghread.SetupError as exc:
        raise LaunchError(str(exc)) from None
    for obstacle in ghread.written_by_a_box(checked, cfg, writable):
        raise LaunchError(obstacle.said)
    settings: Dict[str, Any] = {"mode": gh_cfg["read"], "repos": list(gh_cfg["repos"]),
                                "public": bool(gh_cfg["public"]), "login": gh_cfg["login"],
                                "home": os.path.expanduser("~"), **source}
    private, said = B.pid_namespace_is_private(apptainer, probe.image, cfg["apptainer"].get("extra_args", []),
                                               env=probe.env())
    if not private:
        raise LaunchError("github.read is on, but walls could not see that a box on this host gets a process "
                          f"namespace of its own ({said}). Without one a box could read the relay's memory, "
                          "which holds the GitHub token.")
    return settings


def _network_for_download(cfg: C.Config, with_network: bool, command: str) -> Dict[str, str]:
    """The network for a command that downloads Claude Code; refuse where boxes have none.

    The box of such a command sources the box home's ``.bashrc`` and runs
    programs from there, which any earlier box may have written.

    - ``host``: nothing to do.
    - ``relay``: the box runs under the relay, like every box.  When the
      list lacks hosts the download needs (the preset ``claude``), they
      are named and asked for, for this one box, default no: otherwise the
      code in the box home would get hosts no box has.
    - ``none``, or ``--with-network``: the whole network for this one box
      takes the flag and a "yes".

    Returns
    -------
    :
        The folders of the relay for `walls.provision.run_in_box`, or nothing.
    """
    network = cfg["apptainer"].get("network", "host")
    if with_network:
        if cfg["github"]["read"] != "off":
            from . import ghread

            # github.read works through the relay only, which this one box does not have.  What it keeps
            # from a box (a GitHub token, another CA) stays out of this one too.
            passed = cfg["shell"]["env_pass"]
            kept_out = ghread.refused_env_pass(passed)
            cfg["shell"]["env_pass"] = [name for name in passed if name not in kept_out]
            cfg["github"]["read"] = "off"
    if network == "host":
        return {}
    if network == "relay" and not with_network:
        from . import presets as PR

        need = [e for e in PR.PRESETS["claude"].entries if e not in PR.OPTIONAL]
        allow = list(cfg["network"]["allow"])
        missing = [e for e in need if e not in PR.normal(allow)]
        if missing:
            click.echo(f"'{command}' downloads Claude Code, and the list of hosts boxes reach lacks: "
                       f"{', '.join(missing)}.\nThe box of this command runs programs from the box home, which "
                       "any earlier box may have written. With a yes they reach these hosts too, in this one box. "
                       "To put them on the list for every box instead: walls net allow claude --global")
            if not click.confirm("Let this one box reach them?", default=False):
                _fail("not started")
            cfg["network"]["allow"] = allow + missing

        def build(**kw) -> Launch:
            kw.pop("relay", None)
            return P.admin_launch(cfg, kw.pop("command", ("true",)), **kw)

        return _start_relay(cfg, str(P.admin_dir(cfg)), build, False)
    if not with_network:
        _fail(f"boxes have no network of their own (apptainer.network is '{network}'), and '{command}' "
              "needs it. "
              f"'{command} --with-network' runs this one box with network; it runs programs from the "
              "box home, which earlier boxes may have written.")
    click.echo("This box sources the box home's .bashrc and runs programs from the box home, which any "
               "earlier box may have written. With --with-network they run with network, once.")
    if not click.confirm("Go on?", default=False):
        _fail("not started")
    cfg["apptainer"]["network"] = "host"
    return {}


def _refused_since(since: str, folder: str) -> List[str]:
    """Targets the relay refused the boxes of *folder* for not being on the list, from the time *since* on."""
    from . import relay as R

    found: List[str] = []
    for e in R.read_log():
        target = e.get("target")
        if (e.get("reason") == R.NOT_LISTED and e.get("folder") == folder and str(e.get("time", "")) >= since
                and isinstance(target, str) and target and target not in found):
            found.append(target)
    return found


@claude.command("install")
@_PRIVATE_PID_OPTION
@_WITH_NETWORK_OPTION
def claude_install(private_pid: Optional[bool], with_network: bool) -> None:
    """Install Claude Code with the official installer, inside a box."""
    try:
        cfg = _admin_cfg(private_pid)
        net = _network_for_download(cfg, with_network, "walls claude install")
        sys.exit(_install_claude(cfg, net))
    except LaunchError as exc:
        _fail_box(exc, "walls claude install")


@claude.command("update")
@_PRIVATE_PID_OPTION
@_WITH_NETWORK_OPTION
def claude_update(private_pid: Optional[bool], with_network: bool) -> None:
    """Run `claude update` inside a box."""
    try:
        cfg = _admin_cfg(private_pid)
        net = _network_for_download(cfg, with_network, "walls claude update")
        sys.exit(_told_what_was_refused(lambda: P.update_claude(cfg, **net), bool(net), "walls claude update", cfg))
    except LaunchError as exc:
        _fail_box(exc, "walls claude update")


@claude.command("prepare")
@click.option("--once", is_flag=True, help="Ask only what was not asked in this folder before, and say nothing else.")
def claude_prepare(once: bool) -> None:
    """Offer what a cloned repository needs, before Claude starts.

    In the top folder of a repository that was cloned, walls asks whether to
    set up 'walls push' and 'walls fetch' for it, and, for a repository on
    GitHub, whether boxes of this folder may read it there with your login.
    Nothing is changed without a yes.

    The shell function 'claude' runs this with --once before it starts a
    box. Run it yourself to be asked again.
    """
    from . import cloned as CL
    from . import push as U

    if os.environ.get("WALLS_BOX") or not _at_terminal():
        if not once:
            _fail("this asks questions: run it at a terminal, outside a box")
        return
    here = C.folder_key(os.getcwd())
    open_ = [what for what in ("push", "github") if not (once and CL.was_asked(here, what))]
    if not open_:
        return
    try:
        address = CL.origin(here)
    except U.PushError as exc:
        if not once:
            _fail(str(exc))
        return
    if address is None:
        if not once:
            click.echo("Nothing to offer: this is not the top folder of a clone with an address walls can use.")
        return
    walled_before = W.writable_place(here, _cfg(here)) is not None
    asked = [_offer_push(here, address, walled_before) if "push" in open_ else False,
             _offer_github(here, address, walled_before) if "github" in open_ else False]
    if not once and not any(asked):
        click.echo("Nothing to offer: this folder has what a clone needs.")


def _from_a_box(walled_before: bool) -> str:
    """What to say about an address that a box could have written."""
    return (" A box could write this folder before, and so this address: check that it is the repository you mean."
            if walled_before else "")


def _offer_push(folder: str, address: str, walled_before: bool) -> bool:
    """Ask whether to set up `walls push` for *address*, and do it; whether there was something to ask."""
    from . import cloned as CL
    from . import push as U

    if U.is_set_up(folder):
        return False
    click.echo(f"\nThis folder is a clone of {address}.{_from_a_box(walled_before)}\n"
               "walls can set up 'walls push' and 'walls fetch' for it. You run them outside the box; they use your "
               "own keys, which no box gets.")
    if click.confirm("Set them up with this address?", default=not walled_before):
        try:
            U.check_git()
            U.setup(folder, address)
        except U.PushError as exc:              # asked again at the next start
            click.echo(f"Not set up: {exc}\nTo do it later: walls push --setup {address}", err=True)
            return True
        click.echo("Set up. To push: walls push BRANCH. To get what others pushed: walls fetch --complete")
    else:
        click.echo("Not set up. To do it later: walls push --setup URL")
    CL.note_asked(folder, "push")
    return True


def _offer_github(folder: str, address: str, walled_before: bool) -> bool:
    """Ask whether boxes of *folder* may read its repository on GitHub, and set it; whether there was something to ask."""
    from . import cloned as CL
    from . import ghread
    from . import menu as M

    repo = CL.on_github(address)
    change = CL.reading(_load_raw(), folder, repo) if repo else None
    if change is None:
        return False
    if change.why_not:
        click.echo(_shown(f"\nBoxes of this folder cannot be let read {repo} on GitHub now: {change.why_not}. "
                          "See 'walls permissions', the screen GitHub."))
        CL.note_asked(folder, "github")
        return True
    after = C.effective_after(_load_raw(), change.edit(folder), folder)
    click.echo(_shown(f"\nwalls can let the boxes of this folder read {repo} on GitHub.{_from_a_box(walled_before)}"))
    for line in M._github_brings(after, True):
        click.echo("  " + line)
    if not click.confirm("Let them read it?", default=False):
        click.echo("Not changed. To do it later: walls claude prepare")
        CL.note_asked(folder, "github")
        return True
    login = ""
    if change.needs_login:
        login = click.prompt("Your GitHub user name, as gh is logged in here (kept for all folders)").strip()
        try:
            ghread.check_login(login)
        except ValueError as exc:
            login = ""
            click.echo(f"{exc}.", err=True)
        if not login:
            click.echo("Not changed.")
            return True
    _edit(lambda raw, _folder: change.edit(folder, login)(raw), folder)
    CL.note_asked(folder, "github")
    click.echo(_shown(f"Boxes started in this folder from now on read {', '.join(change.values['github.repos'])} on "
                      "GitHub. To take it back: walls permissions, the screen GitHub."))
    return True


# --------------------------------------------------------------------------
# image
# --------------------------------------------------------------------------

@walls.group()
def image() -> None:
    """Download, build, list and select .sif images."""


@image.command("pull")
@click.argument("source", required=False)
@click.option("--name", help="Image name (default: image.source_name without SOURCE, "
                             "image.default with it).")
@click.option("--force", is_flag=True, help="Overwrite an existing image.")
def image_pull(source: Optional[str], name: Optional[str], force: bool) -> None:
    """Pull SOURCE into the image dir.

    Without SOURCE, image.source is pulled and named image.source_name
    ('ubuntu' unless configured otherwise).

    Example: walls image pull docker://ubuntu:24.04 --name plain
    """
    cfg = _cfg()
    if not name:
        name = cfg["image"]["default"] if source else cfg["image"]["source_name"]
    try:
        cmd = I.pull_command(cfg, source or cfg["image"]["source"], name, force)
    except LaunchError as exc:
        _fail(str(exc))
    click.echo("$ " + " ".join(cmd))
    sys.exit(_image_run(cfg, cmd))


@image.command("build")
@click.argument("deffile", type=click.Path(exists=True, dir_okay=False))
@click.option("--name", required=True, help="Name of the new image.")
@click.option("--fakeroot", is_flag=True, help="Build with --fakeroot (needed without root).")
@click.option("--force", is_flag=True, help="Overwrite an existing image.")
@click.option("--allow-box-file", is_flag=True,
              help="Build a definition file that lies where a box can write, after showing it and asking.")
@click.option("--allow-box-sources", is_flag=True,
              help="Let the definition copy host files that lie where a box can write.")
def image_build(deffile: str, name: str, fakeroot: bool, force: bool,
                allow_box_file: bool, allow_box_sources: bool) -> None:
    """Build an image from an Apptainer definition file.

    Building a definition file runs it on this machine, as you. A file
    that lies where a box can write is refused unless you pass
    --allow-box-file; walls then shows it and asks, and still refuses the
    parts that run on or copy from the host directly (%setup, %pre,
    %files, %appfiles, a bootstrap other than docker, oras or library).
    """
    from . import deffile as D

    cfg = _cfg()
    place = hostenv.checker(cwd=False)     # the folders boxes have been given, not wherever this is run
    given = os.path.abspath(os.path.expanduser(deffile))
    try:
        text, stages = D.read(given)
        where = place(given)
        if where:
            if not allow_box_file:
                _fail(f"{W.printable(deffile)} is in {where}, a folder a box can write to. Building a "
                      "definition file runs it on this machine, as you, outside any box: it is the same as "
                      "running a program the box wrote. Read it first. To build it all the same: "
                      "'walls image build --allow-box-file ...' (walls shows the file and asks).")
            reach = D.host_reach(stages)
            if reach:
                _fail(f"{W.printable(deffile)} lies where a box can write, and walls does not build such a "
                      "file with parts that run on or read from this machine directly:\n  "
                      + "\n  ".join(reach)
                      + "\nCopy the file to a folder no box can write and build it from there, if you "
                        "have read it and want exactly that.")
            click.echo(f"--- {W.printable(given)} ---")
            click.echo(D.visible(text))
            click.echo("--- end ---")
            click.echo("This file lies where a box can write. Building it runs every line of %post and "
                       "the other sections on this machine as you, with your files in /tmp, your "
                       "processes and your network: the same as running a program the box wrote.")
            if not click.confirm("Build it?", default=False):
                _fail("not built")
        else:
            sources = D.box_writable_sources(stages, os.getcwd(), place)
            if sources and not allow_box_sources:
                _fail("the definition copies files from, or starts from, places a box can write:\n  "
                      + "\n  ".join(sources)
                      + "\nA box could have put anything there, also a link to a file of yours, and it "
                        "would end up in the image. Check them; then '--allow-box-sources' builds it.")
        # Built from a copy no box can reach: the file that was looked at is the file that is built.
        copy = C.walls_home() / "build" / f"{os.getpid()}.def"
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text(text)
        cmd = I.build_command(cfg, str(copy), name, fakeroot, force)
    except D.DefinitionError as exc:
        _fail(str(exc))
    except LaunchError as exc:
        _fail(str(exc))
    click.echo("$ " + " ".join(cmd))
    try:
        rc = _image_run(cfg, cmd)
    finally:
        try:
            copy.unlink()
        except OSError:
            pass
    sys.exit(rc)


@image.command("list")
def image_list() -> None:
    """List images; the default is marked with *."""
    cfg = _cfg()
    found = I.list_images(cfg)
    if not found:
        click.echo(f"no images in {I.image_dir(cfg)}; run 'walls image pull'")
        return
    for name, path, size in found:
        mark = "*" if name == cfg["image"]["default"] else " "
        click.echo(f"{mark} {name:<24} {I.human_size(size):>10}  {path}")


@image.command("use")
@click.argument("name")
@_scope_options
def image_use(name: str, global_: bool, folder: Optional[str]) -> None:
    """Make NAME the default image for the current folder (or --global)."""
    folder = _scope(global_, folder, check=True)
    cfg = _cfg()
    try:
        check_image(I.resolve_existing(cfg, name), cfg, also=[os.getcwd()])
    except FileNotFoundError as exc:
        _fail(f"no such image: {exc}")
    except LaunchError as exc:
        _fail(str(exc))
    raw = _load_raw()
    C.set_value(raw, "image.default", name, folder)
    C.save_raw(raw)
    click.echo(f"default image{_where(folder)}: {name}")


@image.command("rm")
@click.argument("name")
@click.option("--yes", "-y", is_flag=True, help="Do not ask for confirmation.")
def image_rm(name: str, yes: bool) -> None:
    """Delete the image called NAME."""
    cfg = _cfg()
    try:
        p = I.resolve_existing(cfg, name)
    except FileNotFoundError as exc:
        _fail(f"no such image: {exc}")
    if yes or click.confirm(f"Delete {p}?"):
        p.unlink()
        click.echo(f"deleted {p}")


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------



def _config_help() -> str:
    """The help of ``walls config``: the keys come from the table of settings."""
    from . import settings as S

    return ("Show and change settings in ~/.walls/config.toml.\n\n\b\n"
            + "\n".join(S.help_lines()) + "\n\n"
            "Changes apply to the current folder only (--folder DIR for another one); "
            "add --global to make them apply to all folders. Folder settings are stored "
            "in the global file, never in the folder itself. Lists from both levels "
            "are combined. 'walls permissions' changes the common settings in a menu.")


@walls.group(help=_config_help())
def config() -> None:
    pass


@config.command("path")
def config_path_cmd() -> None:
    """Print the path of the config file."""
    click.echo(C.config_path())


@config.command("show")
@click.option("--global", "global_", is_flag=True, help="Show the whole config file: the global settings and those of every folder.")
@click.option("--folder", is_flag=False, flag_value=".", metavar="DIR", help="Show the settings of the folder DIR instead of the current folder.")
@click.option("--effective", is_flag=True, help="Show the merged settings (defaults, global, folder).")
def config_show(global_: bool, folder: Optional[str], effective: bool) -> None:
    """Show the settings: the folder's own, all, or those in effect."""
    raw = _load_raw()
    target = _scope(global_, folder)
    caps = "\n".join(f"# slurm.{k} is {v} for all folders together ({src})"
                     for k, (v, src) in C.user_caps(raw).items())
    if effective:
        click.echo(f"# effective settings{_where(target)}")
        click.echo(C.dumps(C.effective(raw, target)))
        click.echo(caps)
    elif target is not None:
        table = raw.get("folders", {}).get(C.folder_key(target), {})
        click.echo(f"# settings{_where(target)}")
        click.echo(C.dumps(table) if table else "# (none: the global settings apply; see --global and --effective)")
    else:
        click.echo(f"# {C.config_path()}")
        click.echo(C.dumps(raw) if raw else "# (empty: built-in defaults apply; see --effective)")
        click.echo(caps)


@config.command("get")
@click.argument("key")
@click.option("--folder", is_flag=False, flag_value=".", help="Effective value for a folder (no value: the current folder).")
def config_get(key: str, folder: Optional[str]) -> None:
    """Print the effective value of KEY."""
    try:
        s, k = C.split_key(key)
    except C.ConfigError as exc:
        _fail(str(exc))
    val = _cfg(folder if folder is not None else os.getcwd())[s][k]
    click.echo("\n".join(val) if isinstance(val, list) else str(val).lower() if isinstance(val, bool) else val)


def _github_guard(fn, folder: Optional[str], *args) -> None:
    """Refuse a change after which boxes would not start because of ``github.read`` (see `walls.ghstate`).

    A change for all folders that stops the boxes of single folders, by
    settings of their own, is made, and those folders are named.
    """
    from . import ghstate as GS

    raw = _load_raw()

    def edit(table: C.Config) -> None:
        fn(table, *args, folder)

    found = GS.effect(raw, edit, folder, GS.for_typed)
    if found.refused:
        _fail("not changed: a box would not start afterwards. " + found.refused[0].said)
    if folder is not None:
        return
    for other in sorted(raw.get("folders", {})):
        if os.path.isdir(other):
            stopped = GS.effect(raw, edit, other, GS.for_typed).refused
            if stopped:
                click.echo(_shown(f"Warning: a box in {other}, which has settings of its own, will not start: "
                                  + stopped[0].said))


def _edit(fn, folder: Optional[str], *args) -> object:
    raw = _load_raw()
    try:
        _github_guard(fn, folder, *args)
        result = fn(raw, *args, folder)
        C.save_raw(raw)
    except C.ConfigError as exc:
        _fail(str(exc))
    return result


@config.command("set")
@click.argument("key")
@click.argument("values", nargs=-1)
@click.option("--empty", is_flag=True, help="Set a list to no entries, in place of VALUES.")
@_scope_options
def config_set(key: str, values: Sequence[str], empty: bool, global_: bool, folder: Optional[str]) -> None:
    """Set KEY to VALUES (for a list, they replace what it holds).

    \b
    Examples:
      walls config set path.mount_host_path false
      walls config set mounts.ro /data/ref /data/db --folder ~/proj
      walls config set shell.import_aliases true --global
    """
    folder = _scope(global_, folder, check=True)
    if bool(values) == empty:
        _fail("give the new value (or, for a list, --empty for no entries), and not both")
    try:
        value = [] if empty and isinstance(C.default_of(key), list) else C.parse_value(key, list(values))
    except C.ConfigError as exc:
        _fail(str(exc))
    if empty and value != []:
        _fail(f"{key} is not a list: --empty is for lists")
    _check_setting(key, values)
    before = _cfg(folder)
    _edit(C.set_value, folder, key, value)
    click.echo(f"{key}{_where(folder)} = {value!r}")
    if key == "github.read":
        from . import settings as S

        gives = S.loosens(key, before["github"]["read"], value)
        if gives:
            click.echo(f"From the next start on, {gives}."
                       + ("" if before["apptainer"].get("network", "host") == "relay" else
                          " It works with apptainer.network = relay only, which is not set."))
    if key == "apptainer.network" and value == "relay":
        allowed = _cfg(folder).get("network", {}).get("allow", [])
        click.echo("From the next start on, a box has no network but the hosts in network.allow"
                   + (f" ({', '.join(allowed)})" if allowed else " (empty now: 'walls net allow claude' adds "
                      "what Claude Code needs; 'walls net list --presets' shows the others)")
                   + ", and the box of a job it submits has none. A box that is running now keeps its "
                     "network, and so does a job that is already submitted. 'walls net log --summary' shows "
                     "what boxes asked for and did not get.")
    if key == "apptainer.network" and value == "none":
        click.echo("From the next start on, a box and the jobs it submits have no network. A box that is "
                   "running now keeps its network, and so does a job that is already submitted: end those "
                   "boxes, and see 'walls slurm jobs' for the jobs.")


@config.command("unset")
@click.argument("key")
@_scope_options
def config_unset(key: str, global_: bool, folder: Optional[str]) -> None:
    """Remove KEY, so the inherited value applies again."""
    folder = _scope(global_, folder)
    removed = _edit(C.unset_value, folder, key)
    click.echo(f"unset {key}{_where(folder)}" if removed else f"{key} was not set{_where(folder)}")


@config.command("add")
@click.argument("key")
@click.argument("values", nargs=-1, required=True)
@_scope_options
def config_add(key: str, values: Sequence[str], global_: bool, folder: Optional[str]) -> None:
    """Append VALUES to the list KEY (such as mounts.ro)."""
    folder = _scope(global_, folder, check=True)
    try:
        vals = C.parse_value(key, list(values))
    except C.ConfigError as exc:
        _fail(str(exc))
    if not isinstance(vals, list):
        _fail(f"{key} is not a list; use 'walls config set'")
    _check_setting(key, values)
    _edit(C.add_values, folder, key, vals)
    click.echo(f"added to {key}{_where(folder)}: {', '.join(vals)}")


@config.command("remove")
@click.argument("key")
@click.argument("values", nargs=-1, required=True)
@_scope_options
def config_remove(key: str, values: Sequence[str], global_: bool, folder: Optional[str]) -> None:
    """Remove VALUES from the list KEY."""
    folder = _scope(global_, folder)
    try:
        vals = C.parse_value(key, list(values))
    except C.ConfigError as exc:
        _fail(str(exc))
    if not isinstance(vals, list):
        _fail(f"{key} is not a list; use 'walls config unset'")
    n = _edit(C.remove_values, folder, key, vals)
    click.echo(f"removed {n} value(s) from {key}{_where(folder)}")


@config.command("edit")
def config_edit() -> None:
    """Open the config file in $EDITOR (validated after saving)."""
    path = C.config_path()
    if not path.exists():
        C.save_raw({})
    # Started by walls itself: the library would look the editor up through
    # the whole PATH, the walled folder's environment included.
    try:
        editor = hostenv.editor_command()
    except hostenv.HostProgramError as exc:
        _fail(str(exc))
    import subprocess
    rc = subprocess.call([*editor, str(path)], env=hostenv.build("editor"), cwd=str(path.parent))
    if rc != 0:
        _fail(f"the editor ({editor[0]}) ended with exit code {rc}")
    try:
        C.load_raw()
    except C.ConfigError as exc:
        _fail(f"the config file is now invalid, please fix it: {exc}")


@config.command("folders")
@click.option("--prune", is_flag=True, help="Remove settings for folders that no longer exist.")
def config_folders(prune: bool) -> None:
    """List folders that have their own settings."""
    raw = _load_raw()
    folders = raw.get("folders", {})
    if not folders:
        click.echo("no folder-specific settings")
        return
    gone = [f for f in folders if not os.path.isdir(f)]
    for f, table in folders.items():
        keys = ", ".join(f"{s}.{k}" for s, t in table.items() for k in t)
        click.echo(f"{f}{'  (missing)' if f in gone else ''}\n    {keys}")
    if prune and gone:
        for f in gone:
            del folders[f]
        C.save_raw(raw)
        click.echo(f"pruned {len(gone)} folder(s)")


_WALLED_KINDS = {"folder": "walled folder", "rw": "read-write mount",
                 "home": "box home", "work": "scratch folders"}


def _homes() -> List[tuple]:
    """The box homes of single folders: ``(name, path, walled folder or None)``, by name.

    The folder is found among the recorded walled folders, by the name
    walls gives the home of each; a home whose folder was moved, deleted or
    dropped from the record has none.
    """
    root = C.homes()
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    of = {W.scratch_name(e.path): e.path for e in W.entries() if e.kind == "folder"}
    return [(name, root / name, of.get(name)) for name in names if not os.path.islink(root / name)
            and (root / name).is_dir()]


def _size(path: Path) -> int:
    """The bytes of the files under *path*; links are counted as links, not followed."""
    total = 0
    for folder, _dirs, files in os.walk(path, onerror=lambda exc: None):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def _mb(size: int) -> str:
    return f"{size / 1e6:.0f} MB" if size >= 1e6 else f"{size / 1e3:.0f} kB"


def _uses_here(path: Path) -> List[int]:
    """The processes of yours on this machine whose command line names *path* (a box with that home)."""
    found: List[int] = []
    want = str(path).encode()
    for name in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != os.getuid():
                continue
            with open(f"/proc/{name}/cmdline", "rb") as fh:
                parts = fh.read().split(b"\0")
        except OSError:
            continue
        if any(part == want or part.startswith(want + b":") or part.startswith(want + b"/") for part in parts):
            found.append(int(name))
    return found


def _ago(when: Optional[float]) -> str:
    """How long ago *when* was, in days, as it is said to a person."""
    import time

    if when is None:
        return "last used: not known"
    days = int((time.time() - when) // 86400)
    return f"last used {time.strftime('%Y-%m-%d', time.localtime(when))}" + (
        f" ({days} days ago)" if days > 1 else " (today or yesterday)")


@walls.command("prune")
@click.argument("folders", nargs=-1, metavar="[DIR]...")
@click.option("--older-than", "older_than", metavar="AGE",
              help="Also folders that are still there, when nothing walls keeps for them was written for this "
                   "long: 90d, 12w, 1y, or a number of days. Of those the box home, the scratch folder and the "
                   "push clone are deleted; their settings stay.")
@click.option("--dry-run", is_flag=True, help="Only list what would be deleted.")
@click.option("--unpushed", is_flag=True,
              help="With --yes: also delete a push clone that holds commits which were never pushed.")
@click.option("--yes", "-y", is_flag=True, help="Delete without asking.")
def prune_command(folders: Tuple[str, ...], older_than: Optional[str], dry_run: bool, unpushed: bool,
                  yes: bool) -> None:
    """Delete what walls keeps for folders that no longer exist.

    walls keeps a box home (Claude Code, its login and its conversations),
    a scratch folder, a push clone and settings for each walled folder,
    under ~/.walls and named after the folder's path. They stay when the
    folder is deleted. This command lists them for every folder that is
    gone, with their sizes, and asks for each folder whether to delete
    them (Enter: no). Without a terminal, or with --dry-run, it only
    lists. With DIR, only those folders are looked at.

    A folder that was moved is gone at its old path too: 'walls moved OLD
    NEW' carries what is kept over instead, so use that first.

    Only folders that are gone are offered, unless --older-than AGE is
    given: then also folders that are still there and were not used for
    that long, and of the gone ones only those unused for that long.

    Left alone: a folder of which walls cannot tell whether it is gone
    (the folder it lay in is missing too or is empty, as with a disk that
    is not mounted here); a folder whose box home is in use on this
    machine; and, unless you say yes to it by itself, a push clone that
    holds commits which were never pushed, since they may be the only
    copy. Boxes on other machines and waiting Slurm jobs are not seen.
    The records of Slurm jobs ('walls slurm prune'), the log of refused
    hosts and the images are not touched.
    """
    from . import moved as M
    from . import prune as R
    from .push import PushError

    seed_record()
    raw = _load_raw()
    try:
        seconds = R.age(older_than) if older_than is not None else None
    except ValueError as exc:
        _fail(str(exc))
    only: Optional[List[str]] = None
    if folders:
        only = []
        for typed in folders:
            key = C.folder_key(typed) if os.path.isdir(typed) else M.old_key(typed, raw)
            if key is None or key not in M.known(raw):
                _fail(f"walls keeps nothing for a folder at {_shown(typed)}")
            if os.path.isdir(key) and seconds is None:
                _fail(f"{_shown(key)} is still there. 'walls home remove' deletes its box home; with --older-than "
                      "AGE this command deletes what is kept for a folder that went unused.")
            only.append(key)
    try:
        found = R.find(raw, seconds, only)
    except PushError as exc:                    # git is asked about the push clones
        _fail(f"nothing was deleted: {exc}")
    aside = [] if folders else R.put_aside()
    if aside:
        found.append(R.Kept("", R.GONE, None, aside))
    for kept in found:
        home = next((item.path for item in kept.items if item.kind == "home"), None)
        if home is not None and _uses_here(home):
            kept.held = "a box with its home is running on this machine"
    if not found:
        click.echo("Nothing to delete: every folder walls keeps something for is still there"
                   + (", and none went unused for that long." if seconds is not None else
                      ". (--older-than AGE also offers folders that went unused.)"))
        return
    ask = not dry_run and not yes and _at_terminal()
    total = 0
    for kept in found:
        title = (W.printable(kept.key) if kept.key else "Put aside by 'walls moved --replace'")
        said = {R.GONE: "gone", R.IDLE: "still there, not used", R.UNSURE: "cannot tell whether it is gone"}
        click.echo(f"\n{title}" + (f"    {said[kept.state]}; {_ago(kept.last)}" if kept.key else ""))
        for item in kept.items:
            note = ""
            if item.kind == "push" and item.unpushed is None:
                note = "    (cannot tell whether all its commits were pushed)"
            elif item.kind == "push" and item.unpushed and kept.state != R.IDLE:
                note = f"    ({item.unpushed} commit(s) never pushed: this may be the only copy)"
            click.echo(f"  {_mb(item.size) if item.path else '':>9}  {item.what}"
                       + (f": {item.path.name}" if not kept.key and item.path else "") + note)
        if kept.held:
            click.echo(f"  Left alone: {kept.held}.")
            continue
        if kept.state == R.IDLE:
            click.echo("  Its settings stay, and it stays on the record of walled folders.")
        if dry_run or not (yes or ask):
            total += kept.size
            continue
        if ask and not click.confirm(f"  Delete these ({_mb(kept.size)})?", default=False):
            click.echo("  Kept.")
            continue
        risky = [item for item in kept.items
                 if item.kind == "push" and item.unpushed != 0 and kept.state != R.IDLE]
        also = unpushed if not ask else bool(risky) and click.confirm(
            "  Also the push clone with commits that were never pushed? They cannot be got back", default=False)
        try:
            for line in R.remove(kept, raw, also):
                click.echo(f"  {W.printable(line)}")
        except OSError as exc:
            _fail(f"could not delete: {exc}. What was deleted before stays deleted.")
        total += sum(item.size for item in kept.items if item.path and not item.path.exists())
    if dry_run or not (yes or ask):
        click.echo(f"\n{_mb(total)} could be freed. Nothing was deleted"
                   + (" (--dry-run)." if dry_run else ": run this at a terminal to be asked, or with --yes.")
                   + "\nA folder that was moved and not deleted: walls moved OLD NEW carries these over instead.")
    else:
        click.echo(f"\nFreed {_mb(total)}.")


@walls.group("home")
def home_group() -> None:
    """The box homes of your folders: list them, or remove one.

    The boxes of each walled folder have a home folder of their own, under
    ~/.walls/homes. It holds Claude Code, its
    login and its conversations for that folder, and whatever else boxes of
    the folder wrote into their home.
    """


@home_group.command("list")
@click.option("--size", is_flag=True, help="Also show how large each is. Slow for homes with many files.")
def home_list(size: bool) -> None:
    """List the box homes, with the folder each belongs to."""
    seed_record()
    homes = _homes()
    if not homes:
        click.echo("no folder has a box home yet")
        return
    missing = {name for name, _path, folder in homes if folder and not os.path.isdir(folder)}
    unknown = any(not folder for _name, _path, folder in homes)
    wide = max(len(W.printable(name)) for name, _path, _folder in homes)
    for name, path, folder in homes:
        click.echo((f"{_mb(_size(path)):>9}  " if size else "") + f"{W.printable(name):<{wide}}  "
                   + (W.printable(folder) + (" (folder missing)" if name in missing else "")
                      if folder else "(folder not known)"))
    if missing or unknown:
        click.echo()
    if missing:
        click.echo("(folder missing): the folder is not there any more.\n"
                   "  If you moved it:    walls moved OLD NEW\n"
                   "  If you deleted it:  walls prune          (asks before it deletes anything)")
    if unknown:
        click.echo("(folder not known): walls has no record of it.\n"
                   "  To delete such a home:  walls home remove NAME")


@home_group.command("remove")
@click.argument("which", required=False, metavar="[DIR|NAME]")
@click.option("--yes", "-y", is_flag=True, help="Do not ask.")
def home_remove(which: Optional[str], yes: bool) -> None:
    """Delete the box home of a folder.

    The folder is DIR (default: the current one), or a NAME of 'walls home list'.

    Everything in it is deleted: Claude Code as installed for the folder,
    its login and its conversations there. The folder itself is not
    touched. The next box started in the folder gets a new, empty home.
    Refused while a box with that home runs on this machine; walls cannot
    see boxes on other machines or jobs that are waiting, so make sure
    there are none.
    """
    seed_record()
    homes = {name: (path, folder) for name, path, folder in _homes()}
    if which is not None and which in homes and not os.path.isdir(which):
        name = which
    else:
        name = W.scratch_name(C.folder_key(which or os.getcwd()))
    if name not in homes:
        _fail(f"there is no box home for {W.printable(which or os.getcwd())} (walls home list shows those there are)")
    path, folder = homes[name]
    root = os.path.realpath(C.homes())
    if os.path.realpath(path) != os.path.join(root, name) or os.path.islink(path):
        _fail(f"{W.printable(str(path))} is not a folder of its own under {root}; nothing was deleted")
    running = _uses_here(path)
    if running:
        _fail(f"a box with this home is running on this machine (process {running[0]}); nothing was deleted")
    click.echo(f"The box home {path} ({_mb(_size(path))})"
               + (f" of the folder {W.printable(folder)}" if folder else ", whose folder is not known")
               + ".\nDeleting it deletes Claude Code as installed there, its login and its conversations for "
                 "that folder, and everything else boxes wrote into that home. Boxes on other machines and "
                 "waiting jobs with this home are not seen from here: make sure there are none.")
    if not (yes or click.confirm("Delete it?", default=False)):
        _fail("nothing was deleted")
    shutil.rmtree(path)
    try:
        W.drop(path)
    except OSError:
        pass
    click.echo(f"deleted {path}")


@walls.command("moved")
@click.argument("old", required=False, metavar="[OLD]")
@click.argument("new", required=False, metavar="[NEW]")
@click.option("--replace", is_flag=True,
              help="Put aside what walls keeps for NEW already (a box home, a push clone, scratch: under another "
                   "name, nothing is deleted) and replace its settings.")
@click.option("--yes", "-y", is_flag=True, help="Do not ask.")
def moved(old: Optional[str], new: Optional[str], replace: bool, yes: bool) -> None:
    """Tell walls that a walled folder was moved or renamed.

    OLD is where it was, NEW where it is now.

    walls keeps what belongs to a folder by the folder's path: its
    permissions (walls permissions, walls config, walls net), its box home
    with Claude Code, its login and its conversations, and its push clone
    (walls push). After a move the folder is a new one to walls, with none
    of these. This gives them to the folder at NEW (default: the current
    folder). Walled folders inside OLD are carried over with it.

    Move the folder yourself first, with no box running in it. Without
    OLD, the folders walls keeps something for that are gone are listed.

    If a box was started in NEW already, walls has made a box home for it
    and refuses; --replace puts that one aside under another name (walls
    home list shows it, walls home remove deletes it).
    """
    from . import moved as M
    from .push import PushError

    seed_record()
    raw = _load_raw()
    if old is None:
        gone = [(key, M.kept(key, raw)) for key in M.known(raw) if not os.path.isdir(key)]
        gone = [(key, has) for key, has in gone if has]
        if not gone:
            click.echo("every folder walls keeps something for is where it was")
        for key, has in gone:
            click.echo(f"{W.printable(key)}   gone; walls keeps {', '.join(has)}")
        if gone:
            click.echo("\nIf one was moved: walls moved OLD NEW")
        return
    key = M.old_key(old, raw)
    if key is None:
        _fail(f"walls keeps nothing for a folder at {old}. 'walls moved' alone lists the folders that are gone.")
    to = os.path.realpath(os.path.expanduser(new or os.getcwd()))
    if not os.path.isdir(to):
        _fail(f"{to} is not a folder that exists: move the folder first, then say where it is now")
    if os.path.lexists(key) and os.path.realpath(key) != to:
        _fail(f"{key} is still there. This is for a folder that was moved; a copy starts as a new folder.")
    if to == key or to.startswith(key + os.sep) or key.startswith(to + os.sep):
        _fail(f"{to} and {key} are the same folder, or one is inside the other")
    cfg = C.effective(raw, to)
    try:
        check_writable(Path(to), cfg, Path(os.path.realpath(os.path.expanduser("~"))), "walled folder")
        problem = mount_problem(to, cfg)
    except LaunchError as exc:
        problem = str(exc)
    if problem:
        _fail(f"walls starts no box in {to}: {problem}")
    try:
        made = M.plan(key, to, raw)
    except PushError as exc:                    # git is asked about the push clone
        _fail(f"nothing was changed: {exc}")
    if not made.settings and not made.moves:
        _fail(f"walls keeps nothing for {key} that could be carried over")
    for move in made.moves:
        running = _uses_here(move.src) if move.kind == "home" else []
        if running:
            _fail(f"a box of the folder is running on this machine (process {running[0]}); nothing was changed")
    if made.in_the_way and not replace:
        _fail("walls keeps something for the new place already:\n  " + "\n  ".join(made.in_the_way)
              + "\nNothing was changed. 'walls moved OLD NEW --replace' puts the folders among these aside under "
                "another name and replaces the settings; nothing is deleted.")
    click.echo(f"{W.printable(key)}\n  is now\n{W.printable(to)}"
               + (f"\n(and {len(made.keys) - 1} walled folder(s) inside it)" if len(made.keys) > 1 else ""))
    click.echo("Boxes started in the new place get what the old one had:")
    for folder in made.settings:
        click.echo(f"  its settings and permissions" + (f" ({W.printable(folder)})" if folder != key else ""))
    for move in made.moves:
        click.echo(f"  its {move.what}" if move.kind != "projects" else f"  {move.what}")
    for line in made.in_the_way if replace else []:
        click.echo(f"  in the way, put aside or replaced: {line}")
    click.echo("Boxes on other machines and waiting jobs of the folder are not seen from here: make sure there "
               "are none.")
    if not (yes or click.confirm("Go on?", default=False)):
        _fail("nothing was changed")
    try:
        for line in M.carry_out(made, raw, replace):
            click.echo(line)
    except (OSError, C.ConfigError, PushError) as exc:
        _fail(f"stopped: {exc}. What is listed above was done; the rest was not.")
    click.echo(f"\nDone. {W.printable(key)} stays on the record of places a box could write "
               f"(walls config walled); to take it out: walls config walled --drop {shlex.quote(key)}\n"
               "Slurm jobs submitted from the old place that have not started will not find the folder, and "
               "today's count of submissions stays with the old place.")


@config.command("walled")
@click.option("--drop", "drop", metavar="DIR", multiple=True,
              help="Take DIR out of the record (it is not put back unless it is walled again).")
def config_walled(drop: Sequence[str]) -> None:
    """List the walled folders and read-write mounts of boxes.

    walls records every folder it walls and every read-write mount it gives.
    A program, a PATH folder or a mount in one of these places is treated as
    something a box may have prepared, also when walls is started somewhere
    else: what runs in one box can leave something for another.

    Drop an entry only for a folder no box was ever let into by mistake, or
    whose content you have looked through: its files are trusted again
    afterwards.
    """
    seed_record()
    for path in drop:
        real = os.path.realpath(os.path.expanduser(path))
        try:
            known = W.drop(real)
        except OSError as exc:
            _fail(f"cannot change the record: {exc}")
        click.echo(f"dropped {W.printable(real)}" if known
                   else f"{W.printable(real)} was not in the record; it will not be added by itself")
    if drop:
        return
    found = W.entries()
    if not found:
        click.echo("nothing recorded yet")
        return
    for entry in found:
        missing = "" if os.path.isdir(entry.path) else "  (missing)"
        click.echo(f"{_WALLED_KINDS.get(entry.kind, entry.kind):17} {W.printable(entry.path)}{missing}")


def main() -> None:  # pragma: no cover
    """Entry point for ``python -m walls``."""
    walls()
