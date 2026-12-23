"""The user's name and email for git in a box (the setting ``git.identity``).

The host's ``~/.gitconfig`` is not in a box: it can name credential helpers
and programs.  walls reads two values from the user's git settings when a box
starts and hands over a file with only these, which git in the box reads as
its system settings (``GIT_CONFIG_SYSTEM``).  That is git's weakest level: a
name set in the box home or in a repository wins.

A box may be able to write a file the user's settings include, so git is run
with bounds on time and output and without trace files, and what comes back is
only ever used as two quoted values.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from . import hostenv

#: The file with the two values, beside ``info.txt`` (`walls.info`).
FILE_NAME = "gitconfig"
#: The longest name or email handed over, and the most git may answer.
MAX_VALUE = 300
MAX_OUTPUT = 64 * 1024
#: Seconds git may take: it reads a few small files.
TIMEOUT = 5.0

#: Variables git puts above every setting; some hand them over with ``shell.env_pass``.
OVERRIDING = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")

_WANTED = r"^(user\.(name|email)$|includeif\.)"


@dataclass
class Identity:
    """What was found on the host: both values, or the reason there is none."""

    name: str = ""
    email: str = ""
    #: Why nothing is handed over, for ``walls doctor``.
    why: str = ""
    #: The reason is a fault to warn about when a box starts, not a choice of the user.
    fault: bool = False

    @property
    def text(self) -> str:
        """The git settings for the box, or an empty string."""
        if self.why or not (self.name and self.email):
            return ""
        return ("# Written by walls: the user's name and email, from their git settings on the host.\n"
                f"[include]\n\tpath = /etc/gitconfig\n[user]\n\tname = {_quoted(self.name)}\n"
                f"\temail = {_quoted(self.email)}\n")


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _fault(why: str) -> Identity:
    return Identity(why=why, fault=True)


def read(also: Sequence[os.PathLike | str] = (), environ: Optional[Dict[str, str]] = None) -> Identity:
    """Read the user's name and email from their git settings on this host.

    Git runs in ``/`` with no repository, so nothing in the walled folder is
    read.  Whatever goes wrong, the answer is an `Identity` with a reason.

    Parameters
    ----------
    also
        Places a box can write that are not in the record yet.
    environ
        The environment to build from (default: that of walls).
    """
    from . import broker  # imported here: only for its bounded run of a program

    try:
        git = hostenv.find("git", also, environ)
    except hostenv.HostProgramError as exc:
        return Identity(why=str(exc))
    env = {k: v for k, v in hostenv.build("plain", also, environ).items() if not k.startswith("GIT_")}
    env.update(hostenv.GIT_NO_TRACE)
    argv = [git, "--git-dir=/dev/null", "config", "-z", "--get-regexp", _WANTED]
    try:
        rc, out, _err = broker.run_bounded(argv, env, "/", TIMEOUT, MAX_OUTPUT, new_session=True)
    except OSError:
        return _fault("git could not be started")
    if rc == broker.TIMED_OUT:
        return _fault("git did not answer in time when asked for your name and email")
    if rc not in (0, 1):                        # 1: none of them is set
        return _fault("git could not read your git settings (see 'git config --global --list')")
    return _parse(out)


def _parse(out: bytes) -> Identity:
    """The answer of ``git config -z --get-regexp``: of a value set twice the last counts."""
    try:
        entries = out.decode("utf-8").split("\0")
    except UnicodeDecodeError:
        return _fault("the name or email in your git settings is not UTF-8")
    found: Dict[str, str] = {}
    for entry in entries:
        key, _, value = entry.partition("\n")
        if key.startswith("includeif."):
            return Identity(why="your git settings have includeIf, so your name or email may differ from folder to "
                                "folder; set them in the project")
        found[key] = value
    name, email = found.get("user.name", "").strip(), found.get("user.email", "").strip()
    missing: List[str] = [key for key, value in (("user.name", name), ("user.email", email)) if not value]
    if missing:
        return Identity(why=f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set in your "
                            "git settings (git config --global)")
    for key, value in (("user.name", name), ("user.email", email)):
        if len(value) > MAX_VALUE or not value.isprintable() or not re.search(r"[^\s.,:;<>\"\\']", value):
            return _fault(f"{key} in your git settings is too long or has characters that cannot be handed over")
    return Identity(name, email)
