"""Loading, merging, validating and writing the walls configuration.

Everything walls keeps lives in one folder, ``~/.walls`` (or ``$WALLS_HOME``):
the configuration, the home folder of the boxes, their scratch folders, the
images and a small cache.  All configuration is in a single global TOML file
there, ``config.toml``.  Settings for individual folders are stored
in that same file under ``[folders."<absolute path>"]`` tables.  Nothing is
ever read from inside a walled folder, so code running in a box cannot change
what the next box is allowed to see.
"""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import tomli_w

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised only on old Pythons
    import tomli as tomllib


Config = Dict[str, Any]

#: The format of the configuration file this walls reads and writes.  It goes
#: up when an older walls would misread the file; a file without a number has
#: format 1, and 1 is not written, for the versions before 0.6.0 stop at it.
#: A new setting needs no new number: an older walls stops at a setting it
#: does not know.
FORMAT = 1

DEFAULTS: Config = {
    "paths": {
        "home": "~/.walls/home",
        "work": "~/.walls/work",
        "images": "~/.walls/images",
        # A home of its own for the boxes of each walled folder, under
        # ~/.walls/homes, in place of the one home in paths.home that all
        # boxes share.  A folder can be given the shared one (false).  An
        # installation of an earlier version whose shared home is in use
        # keeps it until this is set (see `own_home`).
        "own_home": True,
    },
    "image": {
        "default": "ubuntu",
        # A fixed release, not the tag "ubuntu", which follows the newest LTS: the
        # image a pull gives changes only when a walls release changes this line.
        "source": "docker://mcr.microsoft.com/devcontainers/base:ubuntu26.04",
        "source_name": "ubuntu",
    },
    "apptainer": {
        "binary": "auto",
        "private_pid": True,
        "extra_args": [],
        # "host": a box has the network of the host.  "none": a box, and the
        # box of every job it submits, has no network at all.  "relay": no
        # network either, but the hosts in network.allow through a relay
        # that walls runs on the host (see walls.relay); a job's box has none.
        "network": "host",
    },
    "mounts": {
        "ro": [],
        "rw": [],
        "workdir": "host",
    },
    "shell": {
        "import_aliases": False,
        "import_color_aliases": True,
        "prompt": "host",
        "prompt_prefix": r"\[\e[1;35m\][walls]\[\e[0m\] ",
        "env_pass": [
            "TERM", "COLORTERM", "LS_COLORS", "GREP_COLORS", "GCC_COLORS",
            "CLICOLOR", "CLICOLOR_FORCE", "NO_COLOR", "FORCE_COLOR",
            # The account the owner's own Slurm commands use: a name, no login.
            # It does not choose the account of a job from a box: the broker
            # runs Slurm with an environment of its own and with slurm.account.
            "SLURM_ACCOUNT",
        ],
    },
    "path": {
        "mount_host_path": True,
        "exclude": ["/bin", "/sbin", "/usr/*", "/opt/apptainer*", "/opt/singularity*"],
        # A PATH entry ".../bin" needs the folder it lies in (its lib, share
        # and so on).  That folder is mounted only when it is one of these or
        # lies inside one: everything in it becomes readable in a box.
        "parents": ["~/.pixi"],
    },
    # walls refuses to start a box when its own installation lies where a
    # box can write (see walls.selfcheck).  True switches that off.
    "install": {
        "allow_writable": False,
    },
    # walls refuses to start a box on a host where it cannot give the box a
    # session keyring of its own (see walls.launch.own_keyring).  True starts
    # the box with the keyring of the shell, and a warning.
    "launch": {
        "allow_shared_keyring": False,
    },
    # instructions: put a short file where Claude Code reads instructions for
    # every session (/etc/claude-code/CLAUDE.md in the box); it says that this
    # is a walls box and that /walls/info/info.txt holds what the box allows.
    "claude": {
        "instructions": True,
    },
    # With apptainer.network = "relay": the host:port a box may connect to.
    "network": {
        "allow": [],
    },
    # Read-only GitHub through the relay (see walls.ghread).  read: "off",
    # "public" (public repositories, without a login), "own" (the login's own
    # repositories) or "list" (those in repos, as owner/name or owner/*).
    # public, with own and list: read public repositories outside that
    # anonymously.  login: the GitHub account the token must belong to.
    # token_file: a token to use in place of gh's login (best a fine-grained,
    # read-only one).  gh: the gh that gives the login ("auto": the host PATH).
    "github": {
        "read": "off",
        "repos": [],
        "public": False,
        "login": "",
        "token_file": "",
        "gh": "auto",
    },
    # identity: hand the user's name and email, from their git settings on the
    # host, to git in a box (see walls.identity).
    "git": {
        "identity": True,
    },
    # walls push.  allow_old_git: run it with a git older than the security
    # release of May 2024 (for a distribution that patched its older git).
    "push": {
        "allow_old_git": False,
    },
    # Slurm access from a box, through a broker that walls runs outside the
    # box.  max_jobs and max_submissions_per_day count what the boxes of one
    # folder submit; the user_ settings cap all boxes of the user together.
    "slurm": {
        "enabled": False,
        "max_jobs": 4,
        "max_submissions_per_day": 20,
        "user_max_jobs": "auto",
        "user_max_submissions_per_day": "auto",
        "max_time": "00:15:00",
        "max_cpus": 1,
        "max_mem": "1G",
        "max_array": 4,
        "partitions": [],
        "account": "",
        "bin_dir": "/usr/bin",
        "keep_days": 14,
        # Slurm access in a box that shares the host's processes (no private
        # process namespace) is refused: such a box can signal the squeue
        # and sbatch walls runs to keep the limits.  True allows it.
        "allow_shared_pid": False,
    },
}

#: List-valued keys whose entries are filesystem paths (resolved on input).
PATH_LIST_KEYS = {"mounts.ro", "mounts.rw"}
#: Scalar keys whose values are filesystem paths (``~`` is kept, expanded on use).
PATH_KEYS = {"paths.home", "paths.work", "paths.images"}
#: Keys that may not be overridden per folder.
GLOBAL_ONLY_KEYS = {"paths.home", "paths.work", "paths.images", "slurm.bin_dir", "slurm.keep_days",
                    "push.allow_old_git", "github.login", "github.token_file", "github.gh",
                    "slurm.user_max_jobs", "slurm.user_max_submissions_per_day"}
#: Keys that hold a whole number or ``"auto"``, with the folder setting that
#: ``auto`` is worked out from (see `user_caps`).
AUTO_KEYS = {"slurm.user_max_jobs": "slurm.max_jobs",
             "slurm.user_max_submissions_per_day": "slurm.max_submissions_per_day"}
#: Keys that take one of a few words, with the words.
CHOICES = {"apptainer.network": ("host", "none", "relay"), "github.read": ("off", "public", "own", "list")}
#: List keys where a folder's list replaces the global one instead of adding
#: to it (an allowlist must be narrowable per folder).
REPLACE_LIST_KEYS = {"slurm.partitions", "github.repos"}


class ConfigError(Exception):
    """Raised for invalid configuration keys, values or files."""


# --------------------------------------------------------------------------
# Locations
# --------------------------------------------------------------------------

def walls_home() -> Path:
    """Return the folder that holds everything walls keeps.

    This is ``$WALLS_HOME`` if that is set, otherwise ``~/.walls``.
    """
    return expand(os.environ.get("WALLS_HOME") or "~/.walls")


def config_path() -> Path:
    """Return the path of the global configuration file."""
    return walls_home() / "config.toml"


def cache_dir() -> Path:
    """Return the folder for what walls remembers but can work out again."""
    return walls_home() / "cache"


def expand(p: str) -> Path:
    """Expand ``~`` and environment variables in *p* and return an absolute path."""
    return Path(os.path.abspath(os.path.expandvars(os.path.expanduser(p))))


def folder_key(folder: os.PathLike | str) -> str:
    """Return the canonical key (the real absolute path) for a folder."""
    return os.path.realpath(os.path.expanduser(str(folder)))


# --------------------------------------------------------------------------
# Key handling
# --------------------------------------------------------------------------

def known_keys() -> List[str]:
    """Return all valid dotted keys, e.g. ``shell.import_aliases``."""
    return [f"{s}.{k}" for s, table in DEFAULTS.items() for k in table]


def split_key(key: str) -> tuple[str, str]:
    """Split and validate a dotted key into ``(section, name)``."""
    parts = key.split(".")
    if len(parts) != 2 or parts[0] not in DEFAULTS or parts[1] not in DEFAULTS[parts[0]]:
        raise ConfigError(
            f"unknown key {key!r}; valid keys are: {', '.join(known_keys())}"
        )
    return parts[0], parts[1]


def default_of(key: str) -> Any:
    """Return the built-in default value for a dotted key."""
    s, k = split_key(key)
    return DEFAULTS[s][k]


_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def parse_value(key: str, values: List[str]) -> Any:
    """Convert command-line strings to the type of *key*'s default.

    Booleans accept true/false/yes/no/on/off/1/0.  List keys take any number
    of values; scalar keys take exactly one.
    """
    default = default_of(key)
    if isinstance(default, list):
        out = [os_path_value(v) if key in PATH_LIST_KEYS else v for v in values]
        for v in out:
            _check_format(key, v)
        return out
    if len(values) != 1:
        raise ConfigError(f"{key} takes exactly one value")
    v = values[0]
    if key in AUTO_KEYS:
        if v != "auto" and not v.isdigit():
            raise ConfigError(f"{key} expects a whole number or auto, got {v!r}")
        return v if v == "auto" else int(v)
    if isinstance(default, bool):
        low = v.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ConfigError(f"{key} expects a boolean (true/false), got {v!r}")
    if isinstance(default, int):
        if not v.isdigit():
            raise ConfigError(f"{key} expects a whole number, got {v!r}")
        return int(v)
    _check_format(key, v)
    return v


def _check_format(key: str, value: str) -> None:
    """Check the format of a string value (or one list item) of *key*.

    Covers the keys that hold a time, a memory size, an account or partition
    name, or an absolute path; other keys are not checked.
    """
    from . import slurm  # imported here: slurm.py does not import this module

    try:
        if key == "slurm.max_time":
            slurm.parse_time(value)
        elif key == "slurm.max_mem":
            slurm.parse_mem(value)
        elif key == "slurm.account" and value and not slurm.NAME_RE.fullmatch(value):
            raise slurm.PolicyError(f"{value!r} is not a valid account name")
        elif key == "slurm.partitions" and not slurm.NAME_RE.fullmatch(value):
            raise slurm.PolicyError(f"{value!r} is not a valid partition name")
        elif key == "slurm.bin_dir" and not value.startswith("/"):
            raise slurm.PolicyError("it must be an absolute path")
    except slurm.PolicyError as exc:
        raise ConfigError(f"{key}: {exc}") from exc
    if key in ("github.repos", "github.login"):
        from . import ghread

        try:
            (ghread.check_repo_entry if key == "github.repos" else ghread.check_login)(value)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    if key in ("github.token_file", "github.gh") and value and value != "auto" and \
            not os.path.expanduser(value).startswith("/"):
        raise ConfigError(f"{key}: it must be an absolute path")
    if key == "network.allow":
        from . import relay

        try:
            relay.check_entry(value)
        except ValueError as exc:
            raise ConfigError(str(exc)) from None


#: The only arguments ``apptainer.extra_args`` may hold, with whether each
#: takes a value.  A list of what is allowed, not of what is refused: the
#: flags that add or change a mount (``--bind``, ``--mount``, ``--overlay``,
#: ``--home``, ``--workdir``, ``--scratch``, ``--fusemount`` and their short
#: forms) would pass every check walls makes on mounts, and are too many to
#: name.
EXTRA_ARGS_ALLOWED = {
    "--hostname": True, "--uts": False, "--no-umask": False, "--no-eval": False,
    "--no-init": False, "--no-privs": False, "--drop-caps": True, "--security": True,
    "--cpus": True, "--cpu-shares": True, "--cpuset-cpus": True, "--cpuset-mems": True,
    "--memory": True, "--memory-reservation": True, "--memory-swap": True,
    "--pids-limit": True, "--oom-kill-disable": False, "--blkio-weight": True,
    "--net": False, "--network": True, "--network-args": True, "--dns": True,
    "--nv": False, "--rocm": False,
}


def check_extra_args(args: List[str]) -> None:
    """Refuse anything in ``apptainer.extra_args`` that is not in `EXTRA_ARGS_ALLOWED`.

    Raises
    ------
    ConfigError
        Naming the argument and what is allowed.
    """
    allowed = ", ".join(sorted(EXTRA_ARGS_ALLOWED))
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, _value = arg.partition("=")
        if name not in EXTRA_ARGS_ALLOWED:
            raise ConfigError(
                f"apptainer.extra_args: {arg!r} is not allowed. walls checks the mounts of a box "
                "itself, and an argument that adds or changes one would pass those checks; use "
                f"mounts.ro and mounts.rw for mounts. Allowed are: {allowed}")
        takes_value = EXTRA_ARGS_ALLOWED[name]
        if eq and not takes_value:
            raise ConfigError(f"apptainer.extra_args: {name} takes no value")
        if takes_value and not eq:
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                raise ConfigError(f"apptainer.extra_args: {name} needs a value")
            i += 1
        i += 1


def os_path_value(v: str) -> str:
    """Resolve a path given on the command line to an absolute real path."""
    return os.path.realpath(os.path.expanduser(v))


def _newer(where: str) -> str:
    """What to add when the file holds something this walls does not know."""
    from . import __version__

    return (f"{where}. Either it is misspelled, or a newer walls wrote it (this is walls {__version__}): "
            "then upgrade walls")


def check_format(data: Dict[str, Any], where: str) -> None:
    """Take the format number out of *data*, and refuse one this walls does not read.

    Checked before anything else in the file: what a newer format holds may
    not make sense here.
    """
    if "format" not in data:
        return
    number = data.pop("format")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise ConfigError(f"{where}: format must be a whole number from 1")
    if number > FORMAT:
        from . import __version__

        raise ConfigError(f"{where}: written by a newer walls (format {number}; walls {__version__} reads up to "
                          f"{FORMAT}). Upgrade walls")


def validate_table(table: Dict[str, Any], where: str, folder: bool = False) -> None:
    """Check that *table* only contains known keys with values of the right type."""
    for section, entries in table.items():
        if section == "folders" and not folder:
            if not isinstance(entries, dict):
                raise ConfigError(f"{where}: [folders] must be a table")
            for fk, ftable in entries.items():
                if not isinstance(ftable, dict):
                    raise ConfigError(f"{where}: [folders.{fk!r}] must be a table")
                validate_table(ftable, f"{where} [folders.{fk!r}]", folder=True)
            continue
        if section not in DEFAULTS or not isinstance(entries, dict):
            raise ConfigError(_newer(f"{where}: unknown section [{section}]"))
        for name, value in entries.items():
            key = f"{section}.{name}"
            default = default_of_safe(section, name)
            if default is None:
                raise ConfigError(_newer(f"{where}: unknown key {key!r}"))
            if folder and key in GLOBAL_ONLY_KEYS:
                raise ConfigError(f"{where}: {key} can only be set globally")
            if key in AUTO_KEYS:
                if value != "auto" and not (isinstance(value, int) and not isinstance(value, bool) and value >= 0):
                    raise ConfigError(f"{where}: {key} must be a whole number or \"auto\"")
                continue
            if isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, int):
                ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
            elif isinstance(default, list):
                ok = isinstance(value, list) and all(isinstance(x, str) for x in value)
            else:
                ok = isinstance(value, str)
            if not ok:
                raise ConfigError(
                    f"{where}: {key} must be of type {type(default).__name__}"
                )
            for item in value if isinstance(value, list) else [value]:
                if not isinstance(item, str):
                    continue
                try:
                    _check_format(key, item)
                except ConfigError as exc:
                    raise ConfigError(f"{where}: {exc}") from exc
            if key == "apptainer.extra_args":
                try:
                    check_extra_args(value)
                except ConfigError as exc:
                    raise ConfigError(f"{where}: {exc}") from exc
            if key in CHOICES and value not in CHOICES[key]:
                words = [repr(w) for w in CHOICES[key]]
                raise ConfigError(f"{where}: {key} must be {', '.join(words[:-1])} or {words[-1]}")
            if key == "mounts.workdir" and value != "host" and not value.startswith("/"):
                raise ConfigError(
                    f"{where}: {key} must be 'host' or an absolute path"
                )


def default_of_safe(section: str, name: str) -> Any:
    """Return the default for ``section.name`` or ``None`` if unknown."""
    return DEFAULTS.get(section, {}).get(name)


# --------------------------------------------------------------------------
# Reading and writing
# --------------------------------------------------------------------------

def load_raw(path: Optional[Path] = None) -> Config:
    """Read the global config file as a plain dict (empty if it does not exist)."""
    path = path or config_path()
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    check_format(data, str(path))
    validate_table(data, str(path))
    return data


def save_raw(data: Config, path: Optional[Path] = None) -> Path:
    """Validate and atomically write *data* to the global config file."""
    path = path or config_path()
    validate_table(data, str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".toml.tmp")
    with open(tmp, "wb") as fh:
        tomli_w.dump({**({"format": FORMAT} if FORMAT > 1 else {}), **_prune_empty(data)}, fh)
    os.replace(tmp, path)
    return path


def _prune_empty(data: Config) -> Config:
    """Drop empty tables so the written file stays tidy."""
    out: Config = {}
    for k, v in data.items():
        if isinstance(v, dict):
            v = _prune_empty(v)
            if not v:
                continue
        out[k] = v
    return out


# --------------------------------------------------------------------------
# Merging
# --------------------------------------------------------------------------

def _dedup(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def merge(base: Config, override: Config) -> Config:
    """Merge *override* into a copy of *base*.

    Scalars are replaced; lists are concatenated (duplicates removed, order
    kept) so that, e.g., a folder's ``mounts.ro`` adds to the global list.
    The lists in `REPLACE_LIST_KEYS` are replaced instead.
    """
    out = copy.deepcopy(base)
    for section, entries in override.items():
        if section == "folders":
            continue
        tgt = out.setdefault(section, {})
        for k, v in entries.items():
            if (isinstance(v, list) and isinstance(tgt.get(k), list)
                    and f"{section}.{k}" not in REPLACE_LIST_KEYS):
                tgt[k] = _dedup(tgt[k] + list(v))
            else:
                tgt[k] = copy.deepcopy(v)
    return out


def effective(raw: Config, folder: Optional[os.PathLike | str] = None) -> Config:
    """Return the settings in effect: defaults, then global, then *folder* settings.

    Each level is merged into the one before it (see `merge`): a
    scalar replaces the earlier value and a list is added to the earlier
    list.

    Parameters
    ----------
    raw
        The configuration as read from the file (see `load_raw`).
    folder
        The folder whose own settings are applied last.  If None, only the
        defaults and the global settings are used.

    Returns
    -------
    :
        The complete configuration, with every key present.
    """
    cfg = merge(DEFAULTS, raw)
    if folder is not None:
        ftable = raw.get("folders", {}).get(folder_key(folder))
        if ftable:
            cfg = merge(cfg, ftable)
    for name, default in DEFAULTS["paths"].items():
        if isinstance(default, str) and cfg["paths"][name] == default:  # the built-in folders follow $WALLS_HOME
            cfg["paths"][name] = str(walls_home() / name)
    own = own_home(raw, folder, shared=cfg["paths"]["home"])
    cfg["paths"]["own_home"] = own
    if own and folder is not None:
        cfg["paths"]["home"] = str(own_home_path(folder))
    return cfg


def own_home_path(folder: os.PathLike | str) -> Path:
    """Where the home of the boxes of the walled *folder* is, when it has one of its own.

    Under the walls home, which no box can write, and named like the
    folder's scratch folder: the last part of the path and a short hash of
    all of it.
    """
    from .walled import scratch_name

    return walls_home() / "homes" / scratch_name(folder_key(folder))


def shared_home_in_use(shared: os.PathLike | str) -> bool:
    """Whether Claude Code was installed or run in the home that all boxes share (*shared*)."""
    home = expand(str(shared))
    return any(os.path.lexists(home / name) for name in (".claude", ".claude.json", ".local/bin/claude"))


def own_home(raw: Config, folder: Optional[os.PathLike | str] = None, shared: Optional[str] = None) -> bool:
    """Whether the boxes of *folder* (None: of a folder with nothing set) have a home of their own.

    What is set for the folder counts, then what is set for all folders.
    Where neither is set, the answer is yes, with one exception: an
    installation whose shared home is in use.  That is one of an earlier
    version, where every folder's Claude Code, login and conversations
    are in the shared home; it keeps the shared home until the owner has
    said which it is to be (``walls setup`` asks).

    Parameters
    ----------
    raw
        The configuration as read from the file.
    folder
        The walled folder, or None.
    shared
        The shared home, when the caller has worked it out already.
    """
    tables = [raw.get("folders", {}).get(folder_key(folder), {})] if folder is not None else []
    for table in (*tables, raw):
        value = table.get("paths", {}).get("own_home") if isinstance(table.get("paths"), dict) else None
        if isinstance(value, bool):
            return value
    if shared is None:
        shared = raw.get("paths", {}).get("home") if isinstance(raw.get("paths"), dict) else None
        shared = shared or str(walls_home() / "home")
    return not shared_home_in_use(shared)


def own_home_undecided(raw: Config) -> bool:
    """Whether this is an installation of an earlier version that was not asked yet: the shared home is in use
    and nothing is set for all folders."""
    paths = raw.get("paths", {}) if isinstance(raw.get("paths"), dict) else {}
    return not isinstance(paths.get("own_home"), bool) and shared_home_in_use(
        paths.get("home") or str(walls_home() / "home"))


def user_caps(raw: Config) -> Dict[str, tuple]:
    """Work out the limits that hold for all boxes of the user together.

    Each of the keys in `AUTO_KEYS` is either a number set globally or
    ``auto``: the largest value its folder setting has anywhere in the
    configuration (globally, or the built-in default where nothing is set
    globally, and in every folder's table).  That is the most any box could
    reach while each box held all of the user's jobs against its own
    folder's limit, so a configuration from before these keys existed keeps
    the bound it had.

    Parameters
    ----------
    raw
        The configuration as read from the file (see `load_raw`).

    Returns
    -------
    :
        Per key without its section (``user_max_jobs``, ...): the limit and
        where it comes from, as text.
    """
    out: Dict[str, tuple] = {}
    glob = effective(raw)
    for key, folder_key_ in AUTO_KEYS.items():
        (s, k), (fs, fk) = split_key(key), split_key(folder_key_)
        value = glob[s][k]
        if value != "auto":
            out[k] = (int(value), f"{key}, set globally")
            continue
        is_set = fk in raw.get(fs, {})
        best = (glob[fs][fk], f"{folder_key_}, " + ("set globally" if is_set else "the built-in default"))
        for path, table in sorted(raw.get("folders", {}).items()):
            v = table.get(fs, {}).get(fk)
            if v is not None and v > best[0]:
                best = (v, f"{folder_key_} of the folder {path}")
        out[k] = (best[0], f"auto: the largest {best[1]}")
    return out


# --------------------------------------------------------------------------
# Editing
# --------------------------------------------------------------------------

def _target(raw: Config, folder: Optional[str], create: bool) -> Optional[Config]:
    if folder is None:
        return raw
    folders = raw.setdefault("folders", {}) if create else raw.get("folders", {})
    key = folder_key(folder)
    if create:
        return folders.setdefault(key, {})
    return folders.get(key)


def set_value(raw: Config, key: str, value: Any, folder: Optional[str] = None) -> None:
    """Set *key* to *value* globally or for *folder*."""
    s, k = split_key(key)
    if folder is not None and key in GLOBAL_ONLY_KEYS:
        raise ConfigError(f"{key} can only be set globally (walls config set --global)")
    tgt = _target(raw, folder, create=True)
    tgt.setdefault(s, {})[k] = value


def unset_value(raw: Config, key: str, folder: Optional[str] = None) -> bool:
    """Remove *key* (reverting to the inherited value).  Returns True if removed."""
    s, k = split_key(key)
    tgt = _target(raw, folder, create=False)
    if not tgt or k not in tgt.get(s, {}):
        return False
    del tgt[s][k]
    if not tgt[s]:
        del tgt[s]
    if folder is not None and not tgt:
        del raw["folders"][folder_key(folder)]
    return True


def add_values(raw: Config, key: str, values: List[str], folder: Optional[str] = None) -> None:
    """Append *values* to the list *key* at the given level."""
    if not isinstance(default_of(key), list):
        raise ConfigError(f"{key} is not a list; use 'walls config set'")
    s, k = split_key(key)
    tgt = _target(raw, folder, create=True)
    cur = tgt.setdefault(s, {}).get(k, [])
    tgt[s][k] = _dedup(list(cur) + values)


def remove_values(raw: Config, key: str, values: List[str], folder: Optional[str] = None) -> int:
    """Remove *values* from the list *key* at the given level; return how many were removed."""
    if not isinstance(default_of(key), list):
        raise ConfigError(f"{key} is not a list; use 'walls config unset'")
    s, k = split_key(key)
    tgt = _target(raw, folder, create=False)
    if not tgt or k not in tgt.get(s, {}):
        return 0
    before = tgt[s][k]
    after = [x for x in before if x not in values]
    tgt[s][k] = after
    return len(before) - len(after)


def effective_after(raw: Config, edit: Any, folder: Optional[str]) -> Config:
    """The settings in effect in *folder* once *edit* has changed a copy of *raw*."""
    new = copy.deepcopy(raw)
    edit(new)
    return effective(new, folder)


def dumps(data: Config) -> str:
    """Render a config dict as TOML text."""
    return tomli_w.dumps(_prune_empty(data))
