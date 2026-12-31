"""The shell functions that ``walls setup`` puts into the shell's file: ``claude`` and ``git``.

The second one, ``git``, is a guard for the host: in a repository that a
box can write it refuses the git commands that would run what the box
wrote in ``.git/config`` and ``.git/hooks``.  See `git_block`.  The first:

With it, ``claude`` typed on a cluster front end starts Claude Code in a
walls box as an interactive Slurm job.  It is a shell function and not an
alias, so that it can tell where it is run: in a box it is the box's own
``claude``, in a Slurm job it starts a box without a job of its own.  What
stands before a first ``--`` goes to ``srun``, if it begins with an option:
``claude mcp add NAME -- COMMAND`` has a ``--`` of its own.

The function stands between two marker lines, so that a later setup finds
it, can replace it, and never adds a second one.  Everything that is typed
by a person and ends in the file (time, memory, account) is checked against
a narrow pattern first: the file is run by every shell the person opens.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Optional

#: The lines the function stands between.
BEGIN = "# >>> walls: claude in a box >>>"
END = "# <<< walls: claude in a box <<<"

#: What the job of a box asks Slurm for when nothing else is said.
TIME = "7-00:00:00"
MEMORY = "8G"

#: What a time, a memory size and an account may look like, as Slurm takes them.
_TIME = re.compile(r"\d+(-\d+)?(:\d+){0,2}\Z")
_MEMORY = re.compile(r"\d+[KMGT]?\Z", re.IGNORECASE)
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")

#: The lines the function ``git`` stands between.
GIT_BEGIN = "# >>> walls: git in a walled folder >>>"
GIT_END = "# <<< walls: git in a walled folder <<<"


def _block_of(begin: str, end: str) -> "re.Pattern[str]":
    """The pattern of the lines between the markers *begin* and *end*, the markers included."""
    return re.compile(re.escape(begin) + r"\n.*?" + re.escape(end) + r"\n?", re.DOTALL)


def _alias_of(name: str) -> "re.Pattern[str]":
    """The pattern of a line that makes an alias *name*."""
    return re.compile(r"^[ \t]*alias[ \t]+(?:-[a-zA-Z]+[ \t]+)*" + re.escape(name) + "=", re.MULTILINE)


class AliasError(ValueError):
    """A value that cannot go into the function, or a file that cannot be written."""


def available() -> bool:
    """Whether the function is of use here: on a host with Slurm, outside a box."""
    return bool(shutil.which("srun")) and not os.environ.get("WALLS_BOX")


def guard_available() -> bool:
    """Whether the function ``git`` is of use here: outside a box, where there is git."""
    return bool(shutil.which("git")) and not os.environ.get("WALLS_BOX")


#: The shells walls looks for; it writes functions for the first two.
_SHELLS = ("bash", "zsh", "fish", "tcsh", "csh", "ksh", "dash", "sh")


def running_shell() -> str:
    """The shell walls was typed in: the nearest one above this process that a person types into, or empty.

    One that runs a script or a command (``bash install.sh``, ``sh -c``)
    is passed over.  Read from ``/proc``, so found on Linux only.
    """
    pid = os.getppid()
    while pid > 1:
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return ""
        name = os.path.basename(args[0]).lstrip("-")
        if name in _SHELLS and all(arg.startswith("-") and (arg.startswith("--") or "c" not in arg)
                                   for arg in args[1:]):
            return name
    return ""


def shell() -> str:
    """The name of the person's shell, such as ``bash``, or empty.

    That is the one walls was typed in, else the login shell in ``SHELL``.
    A site can have a login shell of its own that starts bash
    (``/usr/local/bin/bash-login-check``): the name in it counts.
    """
    found = running_shell()
    if found in ("bash", "zsh"):
        return found
    words = re.split(r"[^a-z]+", os.path.basename(os.environ.get("SHELL", "")))
    return found or next((name for name in _SHELLS if name in words), "")


def rcfile(name: str = "claude") -> Optional[Path]:
    """The file the person's shell reads when it starts, for the function *name*; None where walls writes none.

    ``~/.bashrc`` for bash.  For zsh ``.zshrc`` in ``ZDOTDIR`` or the home
    folder, for ``claude`` only: the lines of ``git`` are for bash.
    """
    if shell() == "bash":
        return Path.home() / ".bashrc"
    if shell() == "zsh" and name == "claude":
        return Path(os.environ.get("ZDOTDIR") or Path.home()) / ".zshrc"
    return None


def login_file() -> Path:
    """The file bash reads at a login: the first that is there of its three, else ``~/.bash_profile``."""
    files = [Path.home() / name for name in (".bash_profile", ".bash_login", ".profile")]
    return next((path for path in files if path.is_file()), files[0])


def read_at_login() -> bool:
    """Whether a login shell has the functions, too.

    zsh reads ``.zshrc`` in every interactive shell.  bash reads
    ``.bashrc`` only in one that is no login shell, so there `login_file`
    has to name it.
    """
    if shell() == "zsh":
        return True
    try:
        lines = login_file().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any("bashrc" in line and not line.lstrip().startswith("#") for line in lines)


def checked(time: str, memory: str, account: str) -> None:
    """Refuse a time, a memory size or an account that Slurm would not take as one."""
    if not _TIME.match(time):
        raise AliasError(f"'{time}' is not a time as Slurm writes it, such as 08:00:00 or 7-00:00:00.")
    if not _MEMORY.match(memory):
        raise AliasError(f"'{memory}' is not a memory size as Slurm writes it, such as 8G.")
    if account and not _ACCOUNT.match(account):
        raise AliasError(f"'{account}' is not the name of a Slurm account.")


def own_command() -> str:
    """The full path of the ``walls`` command that is running, or empty when it cannot be told.

    walls in a conda or virtual environment is on ``PATH`` only while that
    is active, which it is not in a new terminal.
    """
    started = sys.argv[0] if sys.argv else ""
    found = started if os.path.basename(started) == "walls" and os.path.isfile(started) else shutil.which("walls")
    path = os.path.abspath(found) if found else ""
    return path if path.isprintable() else ""


def block(time: str = TIME, memory: str = MEMORY, account: str = "", command: str = "") -> str:
    """The marked lines for the shell's file.

    Parameters
    ----------
    time
        The longest time of the job the box runs in.
    memory
        Its memory for each CPU.
    account
        The Slurm account it is charged to; empty for the default one, or
        the one in ``SLURM_ACCOUNT``.
    command
        The full path of ``walls`` (see `own_command`), used in a shell
        that has none on its ``PATH``; empty to leave that out.
    """
    checked(time, memory, account)
    charged = f" -A {account}" if account else ""
    elsewhere = [f"    command -v walls >/dev/null 2>&1 || walls={shlex.quote(command)}"] if command else []
    return "\n".join([
        BEGIN,
        "# Written by 'walls setup'. 'walls setup --alias' writes it anew; delete these lines to be rid of it.",
        'claude() {',
        '    if [ -n "$WALLS_BOX" ]; then              # in a box: the box\'s own claude',
        '        command claude "$@"',
        '        return',
        '    fi',
        f'    local arg sep="" walls=walls mem=(--mem-per-cpu {memory}) opts=()',
        '    case "$1" in -*)                          # claude SRUN-OPTIONS -- CLAUDE-ARGUMENTS',
        '        for arg in "$@"; do',
        '            if [ "$arg" = "--" ]; then sep=1; break; fi',
        '        done ;;',
        '    esac',
        '    if [ -n "$sep" ]; then',
        '        while [ "$1" != "--" ]; do',
        '            case "$1" in --mem|--mem=*|--mem-per-*) mem=() ;; esac',
        '            opts+=("$1"); shift',
        '        done',
        '        shift',
        '    fi',
        *elsewhere,
        '    "$walls" claude prepare --once || return  # in a new clone: offers walls push, and GitHub to read',
        '    if [ -n "$SLURM_JOB_ID" ]; then           # in a job already: a box, without a job of its own',
        '        [ ${#opts[@]} -eq 0 ] || echo "claude: in a job already, so not used: ${opts[*]}" >&2',
        '        "$walls" run -- claude "$@"',
        '    else',
        f'        srun -t {time} ${{mem[@]+"${{mem[@]}}"}}{charged} \\',
        '            -J "claude-$(basename "$PWD")-$(date +%F-%H:%M:%S)" ${opts[@]+"${opts[@]}"} --pty "$walls" run -- claude "$@"',
        '    fi',
        '}',
        END,
    ]) + "\n"


#: The git commands the guard lets through in a walled repository; they only read.
GIT_READ = ("status", "log", "diff", "show", "blame", "shortlog", "describe", "grep", "ls-files", "ls-tree",
            "rev-parse", "rev-list", "for-each-ref", "merge-base", "name-rev", "whatchanged")


def git_block() -> str:
    """The marked lines of the function ``git``, a guard for walled repositories on the host.

    A box can write ``.git/config`` and ``.git/hooks`` of a repository in a
    place it can write, and git on the host runs what they name.  The
    function looks up the repository the command is for; when that lies in
    a place on walls' record of what boxes can write, then

    - a command that only reads (`GIT_READ`; ``branch``, ``tag`` and
      ``remote`` as plain listings; ``config`` and ``symbolic-ref`` when
      they read) is run with hooks, the file-system monitor, a pager or
      editor from the repository's settings, external diff programs and
      signature checks switched off;
    - every other command is refused, with a line on ``walls push`` and
      ``walls fetch``.

    It is a convenience and no wall: ``command git`` goes past it, it is
    there in interactive bash only, and a filter that ``.gitattributes``
    names is still run by ``git status`` and ``git diff``.
    """
    read = "|".join(GIT_READ)
    return "\n".join([
        GIT_BEGIN,
        "# Written by 'walls setup'. 'walls setup --git-guard' writes it anew; delete these lines to be rid of it.",
        "# In a repository that a walls box can write, git on this host would run what the box wrote in",
        "# .git/config and .git/hooks. This refuses such commands there. 'command git ...' goes past it.",
        "__walls_walled() {      # prints the place a box can write that the repository of folder $1 lies in",
        '    local d h r="${WALLS_HOME:-$HOME/.walls}/walled"',
        '    [ -d "$r" ] || return 1',
        '    d=$(cd "$1" 2>/dev/null && pwd -P) || return 1',
        '    while [ ! -e "$d/.git" ]; do                 # up to the top of the repository',
        '        if [ "$d" = / ]; then return 1; fi',
        '        d="${d%/*}"; [ -n "$d" ] || d=/',
        "    done",
        "    while :; do                                  # and on up: is it in a place on walls' record?",
        '        h=$(printf %s "$d" | sha1sum 2>/dev/null); h="${h:0:20}"',
        '        [ "${#h}" -eq 20 ] || return 1',
        '        if [ -e "$r/$h" ]; then printf \'%s\\n\' "$d"; return 0; fi',
        '        if [ "$d" = / ]; then return 1; fi',
        '        d="${d%/*}"; [ -n "$d" ] || d=/',
        "    done",
        "}",
        "git() {",
        '    local walls_dir="$PWD" walls_cmd="" walls_i=1 walls_a walls_at walls_pos=0 walls_bad="" walls_ok=""',
        '    if [ -n "$WALLS_BOX" ]; then command git "$@"; return; fi',
        "    while [ $walls_i -le $# ]; do                # the options before the command",
        '        walls_a="${!walls_i}"',
        '        case "$walls_a" in',
        "            -C) walls_i=$((walls_i + 1))",
        '                case "${!walls_i}" in /*) walls_dir="${!walls_i}" ;; *) walls_dir="$walls_dir/${!walls_i}" ;; esac ;;',
        '            --git-dir) walls_i=$((walls_i + 1)); walls_dir="${!walls_i}" ;;',
        '            --git-dir=*) walls_dir="${walls_a#--git-dir=}" ;;',
        "            -c|--work-tree|--namespace|--config-env|--attr-source) walls_i=$((walls_i + 1)) ;;",
        "            -*) ;;",
        '            *) walls_cmd="$walls_a"; break ;;',
        "        esac",
        "        walls_i=$((walls_i + 1))",
        "    done",
        '    if [ -z "$walls_cmd" ] || ! walls_at=$(__walls_walled "$walls_dir"); then command git "$@"; return; fi',
        '    for walls_a in "${@:walls_i+1}"; do',
        '        case "$walls_a" in',
        "            -e|--edit|--edit-description|--unset|--unset-all|--add|--replace-all|--remove-section|--rename-section) walls_bad=1 ;;",
        "            -d|-D|-m|-M|-f|--delete|--move|--copy|--force) walls_bad=1 ;;",
        "            -*) ;;",
        "            *) walls_pos=$((walls_pos + 1)) ;;",
        "        esac",
        "    done",
        '    case "$walls_cmd" in',
        f"        {read}) walls_ok=1 ;;",
        '        branch|tag|remote) [ $walls_pos -eq 0 ] && [ -z "$walls_bad" ] && walls_ok=1 ;;',
        '        config|symbolic-ref) [ $walls_pos -le 1 ] && [ -z "$walls_bad" ] && walls_ok=1 ;;',
        "    esac",
        '    if [ -n "$walls_ok" ]; then                  # it only reads: run without what the box may have set',
        '        case "$walls_cmd" in',
        '            diff|show|log|whatchanged) set -- "${@:1:walls_i}" --no-ext-diff --no-textconv "${@:walls_i+1}" ;;',
        '            blame) set -- "${@:1:walls_i}" --no-textconv "${@:walls_i+1}" ;;',
        "        esac",
        '        GIT_PAGER="${GIT_PAGER:-${PAGER:-less}}" command git -c core.hooksPath=/dev/null -c core.fsmonitor=false \\',
        "            -c core.editor=true -c log.showSignature=false -c gpg.program=gpg -c gpg.ssh.program=ssh-keygen \\",
        '            -c gpg.x509.program=gpgsm "$@"',
        "        return",
        "    fi",
        '    {',
        '        echo "git $walls_cmd was not run: a walls box can write $walls_at, and git here would run what"',
        '        echo "the box wrote in .git/config and .git/hooks."',
        '        echo "  to push a branch:              walls push BRANCH"',
        '        echo "  to get what the remote has:    walls fetch [BRANCH]"',
        '        echo "  still run here:                git status, log, diff, show, blame, branch"',
        '        echo "  to run it all the same:        command git $walls_cmd ..."',
        "    } >&2",
        "    return 1",
        "}",
        GIT_END,
    ]) + "\n"


def state(path: Path, wanted: str, name: str = "claude") -> str:
    """What *path* holds now: ``same`` (the lines of *wanted*), ``other`` (marked lines that differ),
    ``alias`` (an alias *name* of the person's own, which would be used before the function) or ``none``.

    The markers are those *wanted* begins and ends with."""
    marked = _block_of(wanted.split("\n", 1)[0], wanted.rstrip("\n").rsplit("\n", 1)[-1])
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "none"
    except OSError as exc:
        raise AliasError(f"{path} cannot be read: {exc.strerror or exc}") from exc
    found = marked.search(text)
    if _alias_of(name).search(marked.sub("", text)):
        return "alias"
    if not found:
        return "none"
    return "same" if found.group(0).rstrip("\n") == wanted.rstrip("\n") else "other"


def write(path: Path, wanted: str) -> None:
    """Put the lines of *wanted* into *path*: in place of marked lines that are there, else at its end.

    The file is written in place and not replaced, so that a ``~/.bashrc``
    that is a link into a folder of dotfiles stays one.
    """
    marked = _block_of(wanted.split("\n", 1)[0], wanted.rstrip("\n").rsplit("\n", 1)[-1])
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape") if path.exists() else ""
        if marked.search(text):
            new = marked.sub(lambda _m: wanted, text, count=1)
        else:
            new = text + ("" if not text or text.endswith("\n") else "\n") + ("\n" if text else "") + wanted
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as out:
            out.write(new)
    except OSError as exc:
        raise AliasError(f"{path} cannot be written: {exc.strerror or exc}") from exc
