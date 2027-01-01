"""What ``walls claude prepare`` offers in a folder that is a clone: a push clone, and reading the repository on GitHub.

The shell function ``claude`` runs it on the front end, before it asks
Slurm for a job: there is a person to ask, and the network and the keys
that ``walls push --setup`` needs.

The address comes from ``.git/config`` of the folder, a file that a box can
write.  So it is only ever offered: it is shown, and used after a yes.
Where a box had the folder before, Enter means no, unless the folder's push
clone, which no box can write, has the same address.  git
is not run in the folder; it reads that one file, without the files it
includes, and an address counts only in one of the plain forms of
`_ADDRESS`, without a password in it.
"""

from __future__ import annotations

import json
import os
import re
import stat
import ssl
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config as C
from . import ghread as G
from . import ghstate as GS
from . import push as U
from . import relay as R

_HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*"
_USER = r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?"
_PATH = r"[A-Za-z0-9_.~][A-Za-z0-9_./~+-]*"
#: ``https://host/path``, ``ssh://user@host/path`` and ``user@host:path``.
_ADDRESS = re.compile(rf"(?:(?:https|ssh)://{_USER}(?P<host>{_HOST})(?::\d+)?/{_PATH}"
                      rf"|{_USER}(?P<scp>{_HOST}):/?{_PATH})\Z")
#: A repository on GitHub, in any of these forms.
_GITHUB = re.compile(rf"(?:https://{_USER}github\.com/|ssh://git@github\.com(?::22)?/|git@github\.com:/?)"
                     r"(?P<repo>[^/]+/[^/]+?)(?:\.git)?/?\Z", re.IGNORECASE)


def usable(address: str) -> bool:
    """Whether *address* has one of the forms that are offered."""
    return bool(_ADDRESS.match(address))


def on_github(address: str) -> Optional[str]:
    """The ``owner/name`` of an *address* on github.com, or None for another one."""
    found = _GITHUB.match(address)
    if not found:
        return None
    try:
        G.check_repo_entry(found.group("repo"))
    except ValueError:
        return None
    return None if found.group("repo").endswith("/*") else found.group("repo")


def origin(folder: str) -> Optional[str]:
    """The address the repository in *folder* was cloned from, or None without one that can be offered.

    Raises:
        PushError: If ``.git`` leads out of the folder, or git cannot be run
            safely on this host.
    """
    config = os.path.join(folder, ".git", "config")
    try:
        if not stat.S_ISREG(os.lstat(config).st_mode):
            return None
    except OSError:
        return None                                 # no repository, or a linked worktree
    key = U.check_folder(folder)
    proc = subprocess.run([U._git_program(), "config", "--file", os.path.join(key, ".git", "config"), "--no-includes",
                           "--get", "remote.origin.url"], cwd="/", env=U._git_env(), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace")
    address = proc.stdout.rstrip("\n")
    return address if proc.returncode == 0 and usable(address) else None


# --------------------------------------------------------------------------
# Reading the repository on GitHub
# --------------------------------------------------------------------------

@dataclass
class Reading:
    """The change of this folder's settings after which its boxes read one repository on GitHub."""

    repo: str
    #: The settings to write for the folder.
    values: Dict[str, Any] = field(default_factory=dict)
    #: ``github.login`` is not set: it has to be asked for, and is set for all folders.
    needs_login: bool = False
    #: Why it cannot be done, in a few words; empty when it can.
    why_not: str = ""
    #: What is missing before boxes can read with a login: ``gh`` (no such program) or ``login`` (gh has none); or empty.
    missing: str = ""
    #: The folder's settings let its boxes read the repository already: only the login is missing.
    allowed: bool = False

    def edit(self, folder: str, login: str = "") -> Any:
        """The change, as a function of the dictionary of the config file."""
        def change(raw: C.Config) -> None:
            for key, value in self.values.items():
                C.set_value(raw, key, value, folder)
            if login:
                C.set_value(raw, "github.login", login, None)
        return change


def reading(raw: C.Config, folder: str, repo: str) -> Optional[Reading]:
    """What it takes for boxes of *folder* to read *repo*, or None when there is nothing to offer.

    That is when they read it already, and when the network of the folder's
    boxes is not limited to a list of hosts: read-only GitHub does not count
    then.  What the folder's boxes read from GitHub now, they still read
    afterwards.
    """
    cfg = C.effective(raw, folder)
    if cfg["apptainer"].get("network", "host") != "relay":
        return None
    github = cfg["github"]
    mode, login = github["read"], github["login"]
    owner, _, name = repo.partition("/")
    if mode in ("own", "list") and G.Scope(mode, login, list(github["repos"])).covers(owner, name):
        if GS.look(cfg, folder).obstacles or github["token_file"] or _logged_in(cfg):
            return None
        return Reading(repo, missing="login", allowed=True)
    repos: List[str] = [repo]
    if mode == "list":
        repos = [*github["repos"], repo]
    elif mode == "own" and login:
        repos = [f"{login}/*", repo]
    out = Reading(repo, {"github.read": "list", "github.repos": repos}, needs_login=not login)
    if mode == "public" and not github["public"]:
        out.values["github.public"] = True
    # with a stand-in for a login that is still to be asked for
    after = GS.look(C.effective_after(raw, out.edit(folder, "" if login else "login"), folder), folder)
    if after.obstacles:
        if after.obstacles[0].short == GS.NO_GH:
            out.missing = "gh"
        else:
            out.why_not = after.obstacles[0].short
        return out
    try:
        token(cfg)                                  # nothing is in the way, so no box can write this gh
    except (G.SetupError, OSError) as exc:
        if github["token_file"]:
            out.why_not = str(exc).rstrip(".")
        else:
            out.missing = "login"
    return out


def _logged_in(cfg: C.Config) -> bool:
    """Whether there is a token (see `token`)."""
    try:
        return bool(token(cfg))
    except (G.SetupError, OSError):
        return False


def token(cfg: C.Config) -> str:
    """The GitHub token boxes would read with, from gh or ``github.token_file``.

    It runs ``gh``: only for a configuration without obstacles (`ghstate.look`).

    Raises:
        SetupError: If there is none.
    """
    source, _checked = G.login_source(cfg, dict(os.environ))
    return G.read_token({**source, "home": os.path.expanduser("~"), "proxies": G.proxies(dict(os.environ))})


def account(cfg: C.Config) -> str:
    """The user name the token of *cfg* belongs to, asked of GitHub.

    Raises:
        SetupError: If there is no token, or GitHub does not take it.
        ConnectionError: If GitHub cannot be reached from here.
    """
    found = token(cfg)
    try:
        proxy, no_proxy = R.host_proxy(dict(os.environ))
        relay = R.Relay((), R.parse_proxy(proxy) if proxy else None, no_proxy, R.own_addresses())
        return G.fetch_login(found, relay.connect)
    except (R.Refused, R.RelayError, OSError, ssl.SSLError) as exc:
        raise ConnectionError(f"GitHub could not be reached ({exc})") from None


def confirmed(folder: str, address: str) -> bool:
    """Whether the push clone of *folder*, which no box can write, has this *address*."""
    try:
        return U.is_set_up(folder) and U.remote_url(U.clone_path(folder)) == address
    except U.PushError:
        return False


# --------------------------------------------------------------------------
# Asked once
# --------------------------------------------------------------------------

def _asked_file() -> Path:
    return C.walls_home() / "cache" / "clone-asked.json"


def _asked() -> Dict[str, List[str]]:
    try:
        found = json.loads(_asked_file().read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def was_asked(folder: str, what: str) -> bool:
    """Whether the question *what* (``push`` or ``github``) was answered for *folder* before.

    ``no-login`` is no question: that a GitHub login is missing was said.
    """
    before = _asked().get(folder)
    return isinstance(before, list) and what in before


def note_asked(folder: str, what: str) -> None:
    """Remember that *what* was answered for *folder*; when that cannot be written it is asked again."""
    seen = _asked()
    before = seen.get(folder)
    seen[folder] = sorted({*(before if isinstance(before, list) else []), what})
    try:
        _asked_file().parent.mkdir(parents=True, exist_ok=True)
        _asked_file().write_text(json.dumps(seen))
    except OSError:
        pass
