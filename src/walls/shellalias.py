"""The ``claude`` function that ``walls setup`` offers to put into ``~/.bashrc``.

With it, ``claude`` typed on a cluster front end starts Claude Code in a
walls box as an interactive Slurm job.  It is a shell function and not an
alias, so that it can tell where it is run: in a box it is the box's own
``claude``, in a Slurm job it starts a box without a job of its own.

The function stands between two marker lines, so that a later setup finds
it, can replace it, and never adds a second one.  Everything that is typed
by a person and ends in the file (time, memory, account) is checked against
a narrow pattern first: the file is run by every shell the person opens.
"""

from __future__ import annotations

import os
import re
import shutil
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

_BLOCK = re.compile(re.escape(BEGIN) + r"\n.*?" + re.escape(END) + r"\n?", re.DOTALL)
_ALIAS = re.compile(r"^[ \t]*alias[ \t]+(?:-[a-zA-Z]+[ \t]+)*claude=", re.MULTILINE)


class AliasError(ValueError):
    """A value that cannot go into the function, or a file that cannot be written."""


def available() -> bool:
    """Whether the function is of use here: on a host with Slurm, outside a box."""
    return bool(shutil.which("srun")) and not os.environ.get("WALLS_BOX")


def rcfile() -> Optional[Path]:
    """``~/.bashrc`` when the login shell is bash; None for another shell, whose file walls does not write."""
    shell = os.path.basename(os.environ.get("SHELL", ""))
    return Path.home() / ".bashrc" if shell == "bash" else None


def checked(time: str, memory: str, account: str) -> None:
    """Refuse a time, a memory size or an account that Slurm would not take as one."""
    if not _TIME.match(time):
        raise AliasError(f"'{time}' is not a time as Slurm writes it, such as 08:00:00 or 7-00:00:00.")
    if not _MEMORY.match(memory):
        raise AliasError(f"'{memory}' is not a memory size as Slurm writes it, such as 8G.")
    if account and not _ACCOUNT.match(account):
        raise AliasError(f"'{account}' is not the name of a Slurm account.")


def block(time: str = TIME, memory: str = MEMORY, account: str = "") -> str:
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
    """
    checked(time, memory, account)
    charged = f" -A {account}" if account else ""
    return "\n".join([
        BEGIN,
        "# Written by 'walls setup'. 'walls setup --alias' writes it anew; delete these lines to be rid of it.",
        "claude() {",
        '    if [ -n "$WALLS_BOX" ]; then              # in a box: the box\'s own claude',
        '        command claude "$@"',
        '    elif [ -n "$SLURM_JOB_ID" ]; then         # in a job already: a box, without a job of its own',
        '        walls -- claude "$@"',
        "    else",
        f'        srun -t {time} --mem-per-cpu {memory}{charged} \\',
        '            -J "claude-$(basename "$PWD")-$(date +%F-%H:%M:%S)" --pty walls -- claude "$@"',
        "    fi",
        "}",
        END,
    ]) + "\n"


def state(path: Path, wanted: str) -> str:
    """What *path* holds now: ``same`` (the lines of *wanted*), ``other`` (marked lines that differ),
    ``alias`` (an alias ``claude`` of the person's own, which would be used before the function) or ``none``."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "none"
    except OSError as exc:
        raise AliasError(f"{path} cannot be read: {exc.strerror or exc}") from exc
    found = _BLOCK.search(text)
    if _ALIAS.search(_BLOCK.sub("", text)):
        return "alias"
    if not found:
        return "none"
    return "same" if found.group(0).rstrip("\n") == wanted.rstrip("\n") else "other"


def write(path: Path, wanted: str) -> None:
    """Put the lines of *wanted* into *path*: in place of marked lines that are there, else at its end.

    The file is written in place and not replaced, so that a ``~/.bashrc``
    that is a link into a folder of dotfiles stays one.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape") if path.exists() else ""
        if _BLOCK.search(text):
            new = _BLOCK.sub(lambda _m: wanted, text, count=1)
        else:
            new = text + ("" if not text or text.endswith("\n") else "\n") + ("\n" if text else "") + wanted
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as out:
            out.write(new)
    except OSError as exc:
        raise AliasError(f"{path} cannot be written: {exc.strerror or exc}") from exc
