"""What each setting is, in words: one table for the help, the docs and the menu.

`walls.config` holds the defaults, the types and the checks.  This module
adds, per key, a label and a help text a person reads, the group it is
shown in, and a function that says whether a change makes the wall
weaker.  Nothing here decides what walls does: `walls config --help`, the
settings page of the docs and `walls permissions` read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import config as C

#: What a change gives away, or None when it gives nothing away.
Loosens = Callable[[Any, Any], Optional[str]]


def _never(old: Any, new: Any) -> Optional[str]:
    return None


def _when_on(reason: str) -> Loosens:
    return lambda old, new: reason if new and not old else None


def _when_off(reason: str) -> Loosens:
    return lambda old, new: reason if old and not new else None


def _when_added(reason: str) -> Loosens:
    def check(old: Any, new: Any) -> Optional[str]:
        added = [v for v in (new or []) if v not in (old or [])]
        return reason if added else None
    return check


def _when_removed(reason: str) -> Loosens:
    def check(old: Any, new: Any) -> Optional[str]:
        removed = [v for v in (old or []) if v not in (new or [])]
        return reason if removed else None
    return check


def _when_larger(reason: str, size: Callable[[Any], float] = float) -> Loosens:
    def check(old: Any, new: Any) -> Optional[str]:
        try:
            return reason if size(new) > size(old) else None
        except Exception:      # a value that cannot be measured ("auto"): not known to be smaller
            return reason if new != old else None
    return check


def _seconds(value: Any) -> float:
    from . import slurm

    return float(slurm.parse_time(str(value)))


def _megabytes(value: Any) -> float:
    from . import slurm

    return float(slurm.parse_mem(str(value)))


#: ``apptainer.network``, from the least a box reaches to the most.
_NETWORK_ORDER = ("none", "relay", "host")


def _network(old: Any, new: Any) -> Optional[str]:
    try:
        wider = _NETWORK_ORDER.index(new) > _NETWORK_ORDER.index(old)
    except ValueError:
        return "the network of boxes changes"
    if not wider:
        return None
    return ("boxes reach everything this machine reaches, also programs of yours that listen on it"
            if new == "host" else "boxes reach the hosts on the list")


def _github_read(old: Any, new: Any) -> Optional[str]:
    """A change of ``github.read``: every mode reads something the others do not."""
    if new == old or new == "off":
        return None
    if new == "public":
        return ("boxes can fetch and install code from any public GitHub repository" if old == "off" else
                "boxes can fetch and install code from any public GitHub repository, not only yours or those listed")
    login = "with your GitHub login, and gh then reads whatever that login can, private repositories included"
    if new == "own":
        return "boxes can read all repositories of your account, " + login
    return "boxes can read the repositories in github.repos, an organization's among them, " + login


@dataclass(frozen=True)
class Setting:
    """One setting, for a reader."""

    #: A few words: what it is.
    label: str
    #: One or two sentences: what it does, and what a larger value gives away.
    help: str
    #: The group it is shown in: a key of `GROUPS`.
    group: str
    #: Whether a change from one value to another weakens the wall, and how.
    #: None: not known, so every change counts as weakening.
    loosens: Optional[Loosens] = None
    #: Whether `walls permissions` holds it.  The menu holds what a box may
    #: read, write, reach and submit.  Left out: how a box looks, which image
    #: it runs, where walls keeps its files, the limits for all folders
    #: together, and every setting that switches a check of walls off (those
    #: take a typed command, named where walls refuses).
    menu: bool = True


#: The groups, in the order they are shown, with a title for each.
GROUPS: Dict[str, str] = {
    "network": "Network",
    "folders": "Folders",
    "slurm": "Slurm jobs",
    "shell": "The shell in a box",
    "image": "Image and Claude Code",
    "advanced": "Checks of walls, and where it keeps its files",
}

_COUNT = "A larger value lets boxes use more of the cluster in your name."

SETTINGS: Dict[str, Setting] = {
    # --- network
    "apptainer.network": Setting(
        "How much of the network a box has",
        "host: everything this machine reaches. relay: only the hosts on the list (network.allow). "
        "none: no network at all. The box of a Slurm job has a network only with host.",
        "network", _network),
    "network.allow": Setting(
        "The hosts a box can reach",
        "Counts with apptainer.network = relay. Each entry is a host and a port (pypi.org:443). A box can "
        "also send data to any host on it. 'walls net allow' adds named sets of hosts.",
        "network", _when_added("boxes can reach the new hosts, and send data there")),
    "github.read": Setting(
        "Read-only GitHub for boxes",
        "Counts with apptainer.network = relay. public: git fetch and downloads of any public repository, "
        "without a login. own: git fetch, downloads and gh reads of the repositories under your "
        "own account (not an organization's), with the gh login of this machine, which the box never holds; "
        "list: of those in github.repos instead. Writing "
        "to GitHub is refused. gh's GraphQL reads reach whatever the login can read. No GitHub host may "
        "then be on network.allow.",
        "network", _github_read),
    "github.repos": Setting(
        "The repositories boxes read on GitHub",
        "With github.read = list: owner/name or owner/* entries (owner/*: all of an account or "
        "organization). A folder's list replaces the global one.",
        "network", _when_added("boxes can read the added repositories")),
    "github.public": Setting(
        "Public GitHub repositories outside the list",
        "With github.read = own or list: true lets boxes fetch and download any public repository, without your "
        "login. That is code from strangers.",
        "network", _when_on("boxes can fetch and install code from any public GitHub repository")),
    "github.login": Setting(
        "The GitHub account of the login",
        "The account the gh login (or github.token_file) must belong to; a box does not start otherwise.",
        "network", lambda old, new: "boxes read with another GitHub account" if new != old else None,
        menu=False),
    "github.token_file": Setting(
        "A GitHub token for boxes to read with",
        "In place of gh's login. Best a fine-grained token that can only read: then GitHub itself refuses "
        "writes too. Mode 0600, outside everything a box sees.",
        "network", lambda old, new: "boxes read with another token" if new != old else None, menu=False),
    "github.gh": Setting(
        "The gh program that gives the login",
        "auto: gh on the PATH of this machine. Or its path. It must lie where no box can write.",
        "advanced", lambda old, new: "another program is run for the GitHub login" if new != old else None,
        menu=False),
    # --- folders
    "mounts.ro": Setting(
        "More folders a box can read",
        "Folders outside the walled folder that a box sees, read-only.",
        "folders", _when_added("boxes can read everything in the new folders")),
    "mounts.rw": Setting(
        "More folders a box can write",
        "Folders outside the walled folder that a box can change and delete in.",
        "folders", _when_added("boxes can change and delete everything in the new folders")),
    "mounts.workdir": Setting(
        "Where the walled folder is in the box",
        "host: at the same path as outside. Or a path, such as /work, to hide where the folder really is.",
        "folders", _never, menu=False),
    "path.mount_host_path": Setting(
        "Programs of this machine in a box",
        "Makes the folders on your PATH readable in a box, so the programs you have outside work inside.",
        "folders", _when_on("boxes can read the folders on your PATH")),
    "path.exclude": Setting(
        "PATH folders that are left out",
        "Patterns of PATH folders that are not made readable in a box (the box has its own /bin and /usr).",
        "folders", _when_removed("boxes can read more of the folders on your PATH"), menu=False),
    "path.parents": Setting(
        "Whole folders around PATH folders",
        "A program in .../bin often needs the folder around it. That folder is made readable only when it is "
        "one of these or lies in one: everything in it can be read in a box.",
        "folders", _when_added("boxes can read everything in the new folders")),
    # --- slurm
    "slurm.enabled": Setting(
        "Slurm jobs from a box",
        "Lets a box submit batch jobs, within the limits below. Each job runs in a box of its own on the "
        "same folder.",
        "slurm", _when_on("boxes can submit jobs in your name, within the limits")),
    "slurm.max_jobs": Setting(
        "Most jobs at once, per folder", "Pending and running jobs that the boxes of one folder may have. "
        + _COUNT, "slurm", _when_larger("boxes can have more jobs at once")),
    "slurm.max_submissions_per_day": Setting(
        "Most submissions a day, per folder", "How many jobs the boxes of one folder may submit in a day. "
        + _COUNT, "slurm", _when_larger("boxes can submit more jobs a day")),
    "slurm.user_max_jobs": Setting(
        "Most jobs at once, all folders", "The same limit for all your boxes together. "
        "auto: the largest limit any one folder has.", "slurm",
        _when_larger("boxes can have more jobs at once"), menu=False),
    "slurm.user_max_submissions_per_day": Setting(
        "Most submissions a day, all folders", "The same limit for all your boxes together. "
        "auto: the largest limit any one folder has.", "slurm",
        _when_larger("boxes can submit more jobs a day"), menu=False),
    "slurm.max_time": Setting(
        "Longest time of a job", "As Slurm writes it: 00:15:00, or 1-00:00:00 for a day. " + _COUNT,
        "slurm", _when_larger("jobs can run longer", _seconds)),
    "slurm.max_cpus": Setting(
        "Most CPUs of a job", _COUNT, "slurm", _when_larger("jobs can take more CPUs")),
    "slurm.max_mem": Setting(
        "Most memory of a job", "As Slurm writes it: 1G, 500M. " + _COUNT,
        "slurm", _when_larger("jobs can take more memory", _megabytes)),
    "slurm.max_array": Setting(
        "Most tasks in an array job", _COUNT, "slurm", _when_larger("array jobs can have more tasks")),
    "slurm.partitions": Setting(
        "Partitions a job may name", "None: jobs go to the cluster's default partition only.",
        "slurm", _when_added("jobs can go to the new partitions")),
    "slurm.account": Setting(
        "The account jobs are charged to", "Empty: your default account.", "slurm"),
    "slurm.keep_days": Setting(
        "Days a finished job's record is kept",
        "The record holds the job's script and Slurm's messages about it ('walls-job-log' in a box).",
        "slurm", _never, menu=False),
    "slurm.bin_dir": Setting(
        "Where Slurm's programs are", "The folder with sbatch and squeue on this cluster.",
        "slurm", menu=False),
    "slurm.allow_shared_pid": Setting(
        "Slurm in a box that shares the machine's processes",
        "Such a box can signal the programs walls runs to keep the limits, so walls refuses it. true "
        "allows it.", "advanced", _when_on("a box could get around the limits on jobs")),
    # --- shell
    "shell.import_aliases": Setting(
        "Your aliases in a box", "Brings the aliases of your shell into the box.", "shell",
        _when_on("boxes can read the text of your aliases"), menu=False),
    "shell.import_color_aliases": Setting(
        "Your colour aliases in a box", "Brings aliases such as ls --color into the box.", "shell", _never, menu=False),
    "shell.prompt": Setting(
        "The prompt in a box", "host: your own prompt. Or the text of a prompt.", "shell", _never, menu=False),
    "shell.prompt_prefix": Setting(
        "What marks the prompt of a box", "Put before the prompt, so a box is told from a plain shell.",
        "shell", _never, menu=False),
    "shell.env_pass": Setting(
        "Environment variables a box gets",
        "Names of variables of your shell that are handed to a box. Apart from these and the proxy settings, "
        "your environment is left out, so that logins and tokens in it stay outside.",
        "shell", _when_added("boxes can read the new variables")),
    # --- image
    "image.default": Setting(
        "The image boxes start from", "A name from 'walls image list'.", "image", _never, menu=False),
    "image.source": Setting(
        "Where the first image comes from", "What 'walls setup' and 'walls image pull' fetch.",
        "image", menu=False),
    "image.source_name": Setting(
        "The name the first image is kept under", "", "image", _never, menu=False),
    "claude.instructions": Setting(
        "Tell Claude that it is in a box",
        "Puts a short file where Claude Code reads its instructions; it says that this is a walls box and "
        "where the limits are written. Off: Claude finds the limits out by running into them.",
        "image", _never, menu=False),
    # --- advanced
    "apptainer.private_pid": Setting(
        "A process list of its own for a box",
        "Off: a box sees, and can signal, your processes on this machine. A limited network and Slurm "
        "need it on.", "advanced", _when_off("boxes can see and signal your processes"), menu=False),
    "apptainer.binary": Setting(
        "The apptainer program", "auto: found on PATH. Or its path.", "advanced", menu=False),
    "apptainer.extra_args": Setting(
        "More arguments for apptainer", "Only arguments that cannot add a mount are taken.",
        "advanced", menu=False),
    "paths.own_home": Setting(
        "A box home of this folder's own",
        "The boxes of a folder have a home folder of their own (under ~/.walls/homes), so nothing a box "
        "writes there reaches the boxes of another folder. Claude Code is installed and logged in once for "
        "each such home. Off: the folder's boxes use the one home that is shared (paths.home).",
        "folders", _when_off("its boxes share their home folder with the boxes of other folders: what one "
                             "leaves there, another reads and runs")),
    "paths.home": Setting(
        "The shared home folder of boxes", "The home of boxes of folders that have none of their own "
        "(paths.own_home off). Not your own home folder.", "advanced", menu=False),
    "paths.work": Setting(
        "The scratch folders of boxes", "Where a box's /tmp is kept, per walled folder.",
        "advanced", menu=False),
    "paths.images": Setting(
        "Where images are kept", "", "advanced", menu=False),
    "install.allow_writable": Setting(
        "Run walls from a folder a box can write",
        "walls refuses to start a box when its own programs lie where a box can change them. true "
        "switches that off (for developing walls itself).",
        "advanced", _when_on("a box could change what walls itself runs, outside any box"), menu=False),
    "launch.allow_shared_keyring": Setting(
        "Start a box that shares your session keyring",
        "walls refuses to start a box that it cannot give a keyring of its own. true starts it with "
        "yours, and a warning.",
        "advanced", _when_on("a box could read keys in your session keyring, a Kerberos ticket for example")),
    "git.identity": Setting(
        "Your name and email for commits in a box",
        "walls reads user.name and user.email from your git settings on this machine and gives them to git in a "
        "box, and nothing else of those settings. A name set in the project comes first. Commits Claude makes "
        "then carry your name, with nothing that marks them as Claude's.",
        "shell", _when_on("boxes see your name and email, and can make commits with them"), menu=False),
    "push.allow_old_git": Setting(
        "walls push with an old git",
        "walls push refuses a git from before the security release of May 2024. true allows it, for a "
        "system that patched its older git.",
        "advanced", _when_on("an unpatched old git can be made to run code from the repository"), menu=False),
}


#: What `loosens` says for a setting without a rule.
UNKNOWN = "walls cannot tell whether this change weakens the wall"


class SettingsError(Exception):
    """A value that cannot be a setting."""


def kind(key: str) -> str:
    """What sort of value *key* holds: ``bool``, ``choice``, ``number``, ``list`` or ``text``.

    From the type of the default and `walls.config.CHOICES`, not from this table.
    """
    if key in C.CHOICES:
        return "choice"
    default = C.default_of(key)
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int) or key in C.AUTO_KEYS:
        return "number"
    if isinstance(default, list):
        return "list"
    return "text"


def global_only(key: str) -> bool:
    """Whether *key* counts for all folders only."""
    return key in C.GLOBAL_ONLY_KEYS


def loosens(key: str, old: Any, new: Any) -> Optional[str]:
    """What changing *key* from *old* to *new* gives away, or None when nothing.

    A key whose entry has no rule counts as loosening with every change.
    """
    if old == new:
        return None
    rule = SETTINGS[key].loosens
    if rule is None:
        return UNKNOWN
    return rule(old, new)


def shown(value: Any) -> str:
    """A value as `walls config` takes it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) if value else "(none)"
    return str(value) if value != "" else "(empty)"


def by_group() -> List[Tuple[str, str, List[str]]]:
    """``(group, title, keys)`` for every group, keys in the order of the table."""
    return [(group, title, [k for k, s in SETTINGS.items() if s.group == group]) for group, title in GROUPS.items()]


def help_lines(width: int = 35) -> List[str]:
    """The list of keys for ``walls config --help``: per group, a key and its label."""
    lines: List[str] = []
    for _group, title, keys in by_group():
        lines.append(f"{title}:")
        for key in keys:
            notes = ([" or ".join(C.CHOICES[key])] if key in C.CHOICES else []) + (["global"] if global_only(key) else [])
            lines.append(f"  {key:<{width}} {SETTINGS[key].label}" + (f"  ({'; '.join(notes)})" if notes else ""))
    return lines


def page() -> str:
    """The settings page of the docs, as Markdown."""
    out = ["---", 'title: "Settings"', "---", "",
           "Every setting of walls, generated from the table the program itself reads "
           "(`walls.settings`). Change one with `walls config set KEY VALUE` (a list: `walls config add KEY VALUE`), "
           "add `--global` for all folders; "
           "`walls permissions` does the same in a menu.", ""]
    for _group, title, keys in by_group():
        out += [f"## {title}", "", "| Setting | Default | What it is |", "|---|---|---|"]
        for key in keys:
            s = SETTINGS[key]
            default = shown(C.default_of(key)).replace("|", "\\|")
            text = s.label + ". " + s.help if s.help else s.label + "."
            notes = []
            if key in C.CHOICES:
                notes.append("One of: " + ", ".join(C.CHOICES[key]) + ".")
            if global_only(key):
                notes.append("For all folders only.")
            if not s.menu:
                notes.append("Not in `walls permissions`.")
            out.append(f"| `{key}` | `{default}` | {' '.join([text.replace('|', chr(92) + '|')] + notes)} |")
        out.append("")
    return "\n".join(out)


def check(keys: Sequence[str]) -> None:
    """Fail when the table and the defaults do not hold the same keys."""
    missing = [k for k in keys if k not in SETTINGS]
    extra = [k for k in SETTINGS if k not in keys]
    if missing or extra:
        raise SettingsError(f"settings without an entry: {missing}; entries without a setting: {extra}")
