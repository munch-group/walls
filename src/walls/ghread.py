"""Read-only GitHub for a box: the relay reads and filters what goes to GitHub.

With ``github.read`` set (``public``, ``own`` or ``list``) and
``apptainer.network = relay``, the relay (see `walls.relay`) does not tunnel
the hosts in `INTERCEPTED`.  It ends the TLS of the box itself, with a
certificate from a CA made for this box alone, reads exactly one HTTP
request per connection, checks it against the rules of this module, and
sends a request it builds itself onward, with ``own`` and ``list`` with the
host's GitHub token added.  The box never holds the token.  With ``public``
there is none: only what anyone can read is read.

What the rules let through only reads:

- ``github.com``: git's fetch (``info/refs?service=git-upload-pack`` and
  ``git-upload-pack``), release downloads, archives and raw files;
- ``codeload.github.com``: archives;
- ``raw.githubusercontent.com``: files of a repository;
- ``release-assets.githubusercontent.com``: its addresses name no
  repository, so only those GitHub redirected this box to are passed on;
- ``api.github.com``: ``GET``/``HEAD`` under ``/repos/OWNER/REPO``, a few
  paths about the login itself, but not a repository's webhooks and the
  secrets GitHub found in it, and without the token to clone with that
  GitHub can put into its answers; and GraphQL documents that contain neither
  ``mutation`` nor ``subscription`` (GraphQL and the login's own paths not
  with ``public``: GitHub answers them to a login only).  The logs and
  artifacts of Actions are kept on storage hosts GitHub redirects to: the
  relay follows that redirect itself (`store_address`), and the box reaches
  none of them.

Repositories outside the scope (``github.read``, ``github.repos``) are
refused, or with ``github.public`` read without any token.  GraphQL is not
limited to the scope: it reads what the token can read.

The module holds the pure rules (tested without a network), the parts of
the start that check a box's settings, and the handler the relay runs for
one intercepted connection.
"""

from __future__ import annotations

import base64
import fnmatch
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import unquote

#: The hosts the relay reads requests of, instead of tunnelling them.
RAW = "raw.githubusercontent.com"
ASSETS = "release-assets.githubusercontent.com"
INTERCEPTED = ("github.com", "api.github.com", "codeload.github.com", RAW, ASSETS)

#: Name endings that belong to GitHub.  With ``github.read`` on, none may
#: be on ``network.allow`` (it would be a tunnel around the filter), except
#: the download hosts in `EXEMPT`.
GITHUB_DOMAINS = ("github.com", "githubusercontent.com", "ghcr.io", "github.io", "githubapp.com",
                  "githubassets.com", "githubcopilot.com", "github.ai", "github.dev", "ghe.com")
#: GitHub hosts that only serve downloads, and may stay on the list.  The
#: first two are filtered all the same: the relay looks at `INTERCEPTED` first.
EXEMPT = (ASSETS, RAW, "objects.githubusercontent.com", "avatars.githubusercontent.com")

#: Where the box finds the CA bundle (the relay's ``run`` folder in the box).
BUNDLE_NAME = "ca-bundle.pem"
CA_NAME = "walls-ca.pem"

#: What the box puts where its programs ask for a token.  The relay replaces it.
DUMMY_TOKEN = "walls-relay"

#: SSH forms of a GitHub remote that git rewrites to https in a box.
SSH_FORMS = ("git@github.com:", "github.com:", "ssh://git@github.com/", "ssh://git@github.com:22/",
             "ssh://github.com/", "git+ssh://git@github.com/")

#: Variables in ``shell.env_pass`` that would hand the box a token or another CA.
ENV_PASS_REFUSED = ("GH_*", "GITHUB_*", "GIT_CONFIG*", "GIT_ASKPASS", "*_CA_BUNDLE", "*_CERT_FILE",
                    "NODE_EXTRA_CA_CERTS", "SSL_CERT_DIR")

#: Request headers that are passed on (lower case).  Everything else is dropped.
FORWARDED = ("accept", "accept-encoding", "content-type", "git-protocol", "user-agent", "x-github-api-version",
             "graphql-features", "time-zone", "range", "if-range")

#: Limits on what a box sends.
MAX_HEADER = 16384
MAX_BODY = 1 << 20
MAX_PACK_BODY = 256 << 20
HEADER_DEADLINE = 30.0
#: Seconds without a byte before a connection is given up (a large pack is computed first).
IDLE = 600.0
#: A response header from GitHub is at most this long.
MAX_RESPONSE_HEADER = 65536
#: So many addresses of release assets are remembered, each at most so long.
MAX_ASSETS = 500
MAX_ASSET = 8000
#: So many redirects are followed to a log or an artifact of Actions.
MAX_STORE_HOPS = 3

_OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
_REPO = r"[A-Za-z0-9._-]{1,100}"
_PATH_CHARS = re.compile(r"[A-Za-z0-9._~!$&'()*+,=:@/%-]*\Z")
_QUERY_CHARS = re.compile(r"[A-Za-z0-9._~!$&'()*+,=:@/%?-]*\Z")
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


class Refusal(Exception):
    """A request of the box that is not passed on; the text is walls' own."""


class SetupError(Exception):
    """The settings of a box do not allow read-only GitHub as asked."""


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

@dataclass
class Scope:
    """Which repositories are read with the token.

    Parameters
    ----------
    mode
        ``own`` (the login's own account, not its organizations), ``list``,
        or ``public``: nothing is read with a token, and `public` is true.
    login
        The GitHub login of the token (empty with ``public``).
    repos
        With ``list``: ``owner/name`` or ``owner/*``.
    public
        Whether repositories outside the scope may be read without a token.
    """

    mode: str
    login: str
    repos: List[str] = field(default_factory=list)
    public: bool = False

    def covers(self, owner: str, repo: str) -> bool:
        """Whether *owner*/*repo* is in the scope (compared in lower case)."""
        if self.mode == "public":
            return False
        owner, repo = owner.lower(), _bare_repo(repo).lower()
        if self.mode == "own":
            return owner == self.login.lower()
        for entry in self.repos:
            o, _, r = entry.lower().partition("/")
            if o == owner and (r == "*" or r == repo):
                return True
        return False


def check_repo_entry(text: str) -> None:
    """Check one entry of ``github.repos`` (``owner/name`` or ``owner/*``)."""
    if not re.fullmatch(rf"{_OWNER}/(?:\*|{_REPO})", text) or text.endswith("/.") or text.endswith("/.."):
        raise ValueError(f"github.repos: {text!r} is not owner/name or owner/*")


def check_login(text: str) -> None:
    """Check ``github.login``: a GitHub user name."""
    if text and not re.fullmatch(_OWNER, text):
        raise ValueError(f"github.login: {text!r} is not a GitHub user name")


def enabled(cfg: Dict[str, Any]) -> bool:
    """Whether read-only GitHub is on for this configuration."""
    return cfg.get("github", {}).get("read", "off") != "off"


#: After how many seconds the relay asks gh for the token again; gh answers from its file, or replaces the login.
RENEW_AFTER = 60.0

#: How long gh may take. Stopped while it replaces a login, it can lose it: so not a short time.
GH_TIMEOUT = 120

#: Where the folder with walls' own gh is in a box that reads GitHub.
GH_IN_BOX = "/walls/gh"


def in_force(cfg: Dict[str, Any]) -> bool:
    """Whether it counts for a box: ``public`` counts with the relay only, as ``network.allow`` does.

    With ``own`` and ``list`` a box without the relay is refused instead
    (`check_box`): there is a login to keep from it.
    """
    if not enabled(cfg):
        return False
    return cfg["github"]["read"] != "public" or cfg["apptainer"].get("network", "host") == "relay"


def family(host: str) -> bool:
    """Whether *host* is a GitHub name that may not be on the list (see `GITHUB_DOMAINS`)."""
    host = host.lower().rstrip(".")
    if host in EXEMPT:
        return False
    return any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS)


def refused_entries(allow: Sequence[str]) -> List[str]:
    """Entries of ``network.allow`` that may not be there with ``github.read`` on."""
    from . import relay as R

    out = []
    for entry in allow:
        try:
            host, _port = R.parse_target(entry)
        except ValueError:
            continue
        literal = ":" in host or re.fullmatch(r"[0-9.]+", host) is not None
        if literal or family(host):
            out.append(entry)
    return out


def refused_env_pass(names: Sequence[str]) -> List[str]:
    """Names in ``shell.env_pass`` that may not be passed with ``github.read`` on."""
    return [n for n in names if any(fnmatch.fnmatchcase(n, p) for p in ENV_PASS_REFUSED)]


def _gh_config_dir_as_named(environ: Dict[str, str]) -> str:
    if environ.get("GH_CONFIG_DIR"):
        return os.path.abspath(os.path.expanduser(environ["GH_CONFIG_DIR"]))
    base = environ.get("XDG_CONFIG_HOME") or os.path.join(environ.get("HOME") or os.path.expanduser("~"),
                                                          ".config")
    return os.path.abspath(os.path.join(os.path.expanduser(base), "gh"))


def gh_config_dir(environ: Dict[str, str]) -> str:
    """The folder ``gh`` keeps its login in on the host (as gh itself finds it), as a real path."""
    return os.path.realpath(_gh_config_dir_as_named(environ))


def secret_places(cfg: Dict[str, Any], environ: Dict[str, str]) -> List[str]:
    """The paths a box must not see: the gh login and ``github.token_file``.

    ``hosts.yml``, with the token, can itself be a link out of gh's folder:
    some tools that manage dotfiles link single files.
    """
    folder = gh_config_dir(environ)
    places = list(dict.fromkeys([folder, os.path.realpath(os.path.join(folder, "hosts.yml"))]))
    token_file = cfg.get("github", {}).get("token_file", "")
    if token_file:
        places.append(os.path.realpath(os.path.expanduser(token_file)))
    return places


def _overlaps(a: str, b: str) -> bool:
    a, b = a.rstrip("/") or "/", b.rstrip("/") or "/"
    return a == b or a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")


@dataclass(frozen=True)
class Obstacle:
    """One thing in the settings, or on this machine, with which a box with ``github.read`` on does not start."""

    #: The setting it lies in; empty when it lies in none.
    key: str
    #: What the start says: the setting and what to change, with commands.
    said: str
    #: The same in a few words, without commands, for the menu.
    short: str
    #: The entries of a list that are in the way, as written.
    entries: Tuple[str, ...] = ()
    #: A box would not start for this reason with ``github.read`` off either.
    other: bool = False

    @property
    def parts(self) -> List[Tuple[str, str]]:
        """What it is about, to compare two lists of obstacles by: one part for each entry."""
        return [(self.key, e) for e in self.entries] or [(self.key, self.short)]


def in_the_way(cfg: Dict[str, Any], environ: Dict[str, str], seen: Sequence[Tuple[str, str, str]],
               env_pass: Sequence[str], allow: Sequence[str]) -> Iterator[Obstacle]:
    """What keeps a box with the ``github.read`` of *cfg* from starting, in the order the start names it.

    Parameters
    ----------
    seen
        Every host path the box gets: ``(setting, entry as written, path)``.
    env_pass, allow
        ``shell.env_pass`` and ``network.allow``.
    """
    login = cfg["github"]["read"] != "public"       # with public there is no login to protect
    if login and cfg["apptainer"].get("network", "host") != "relay":
        yield Obstacle("apptainer.network",
                       "github.read is on, but apptainer.network is not 'relay'. Read-only GitHub works "
                       "through the relay only: set apptainer.network to relay, or github.read to off.",
                       "reading with your login works only when a box reaches nothing but the hosts on the list")
    bad = refused_entries(allow)
    if bad:
        yield Obstacle("network.allow",
                       f"github.read is on, and network.allow has {', '.join(bad)}. A GitHub host or an IP address on "
                       "the list would be a plain tunnel past the read-only filter. Take it off the list "
                       "('walls net remove HOST'), or set github.read to off.",
                       f"the list of hosts has {', '.join(bad)}, which would be a way around the filter", tuple(bad))
    names = refused_env_pass(env_pass)
    if names:
        yield Obstacle("shell.env_pass",
                       f"github.read is on, and shell.env_pass has {', '.join(names)}. Such a variable could hand the "
                       "box a GitHub token or another CA. Take it out of shell.env_pass.",
                       f"the variable {', '.join(names)} could hand a box a GitHub token or other certificates",
                       tuple(names))
    if not os.path.isfile(OPENSSL):
        yield Obstacle("", f"github.read is on, but {OPENSSL} is not on this host. walls makes a box's certificates "
                           "with it. Install openssl, or set github.read to off.",
                       f"{OPENSSL}, which makes a box's certificates, is not on this machine")
    try:
        host_bundle_path()
    except SetupError as exc:
        yield Obstacle("", str(exc), "this machine's CA certificates were not found")
    if not login:
        return
    for key, entry, place in seen:
        for secret in secret_places(cfg, environ):
            if place and _overlaps(os.path.realpath(place), secret):
                yield Obstacle(key, f"github.read is on, and the box would see {place}, which holds or is inside "
                                    f"{secret}, where the GitHub login is kept. The box could read the token. "
                                    "Remove the mount.",
                               f"a box sees {place}, and could read the GitHub login kept in {secret}", (entry,))
                break
    token_file = cfg.get("github", {}).get("token_file", "")
    if token_file:
        path = os.path.realpath(os.path.expanduser(token_file))
        try:
            st = os.stat(path)
        except OSError:
            yield Obstacle("github.token_file", f"github.token_file: {token_file} cannot be read.",
                           f"the token file {token_file} cannot be read")
            return
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.getuid():
            yield Obstacle("github.token_file", f"github.token_file: {token_file} must be a file of yours with mode "
                                                "0600.",
                           f"the token file {token_file} must be a file of yours that only you can read")


def check_box(cfg: Dict[str, Any], environ: Dict[str, str], seen: Sequence[str], env_pass: Sequence[str],
              allow: Sequence[str]) -> None:
    """Refuse a box with ``github.read`` on whose settings would undo it.

    Parameters
    ----------
    seen
        Every host path the box gets: the walled folder, the mounts, PATH
        mounts and the box home.
    env_pass, allow
        ``shell.env_pass`` and ``network.allow``.

    Raises
    ------
    SetupError
        With the first of `in_the_way`.
    """
    if not in_force(cfg):
        return
    for obstacle in in_the_way(cfg, environ, [("", p, p) for p in seen], env_pass, allow):
        raise SetupError(obstacle.said)


def login_source(cfg: Dict[str, Any], environ: Dict[str, str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Where the token comes from: the parts for `setup`, and the paths no box may write, by what they are.

    Raises
    ------
    SetupError
        When there is no ``gh`` and no ``github.token_file``.
    """
    out = {"gh": "", "token_file": "", "gh_config": gh_config_dir(environ)}
    if cfg["github"]["token_file"]:
        out["token_file"] = os.path.realpath(os.path.expanduser(cfg["github"]["token_file"]))
        return out, {"github.token_file": os.path.abspath(os.path.expanduser(cfg["github"]["token_file"]))}
    gh = _gh_as_named(cfg, environ)
    out["gh"] = os.path.realpath(gh)
    folder = _gh_config_dir_as_named(environ)
    # as named, not resolved: a link on the way may lie where a box can write
    checked = {"the gh that gives the GitHub login": gh, "the folder of gh's login": folder}
    checked.update({f"gh's file {name}": os.path.join(folder, name) for name in ("hosts.yml", "config.yml")})
    return out, checked


def written_by_a_box(checked: Dict[str, str], cfg: Dict[str, Any], writable: Sequence[str]) -> Iterator[Obstacle]:
    """An obstacle for each path of `login_source` that a box could write."""
    from . import walled as W

    for what, path in checked.items():
        place = W.writable_place(path, cfg, also=writable)
        if place:
            yield Obstacle("", f"github.read is on, but {what} ({path}) is inside or reached through {place}, "
                               "which a box can write to. walls runs it outside any box to get the token, so "
                               "a box could put its own there. Set github.gh or github.token_file to a path "
                               "outside it.",
                           f"{what} ({path}) lies in {place}, which a box can write to")


def _gh_as_named(cfg: Dict[str, Any], environ: Dict[str, str]) -> str:
    """The ``gh`` that gives the token, its links not followed: ``github.gh``, else the one walls brings, else ``gh`` on PATH."""
    import shutil

    from . import hostenv

    name = cfg.get("github", {}).get("gh", "auto")
    found = (hostenv.own_program("gh") or shutil.which("gh", path=environ.get("PATH", ""))) if name == "auto" else name
    if not found or not os.path.isfile(found) or not os.access(found, os.X_OK):
        raise SetupError("github.read is on, but no gh was found to take the GitHub login from. Install gh "
                         "and log in on the host ('gh auth login'), or set github.gh to its path, or set "
                         "github.token_file.")
    return os.path.abspath(found)


def proxies(environ: Dict[str, str]) -> Dict[str, str]:
    """The proxy variables of *environ*: on a compute node gh reaches GitHub only through the site's proxy."""
    from . import hostenv

    return {name: environ[name] for name in hostenv.PROXY if environ.get(name)}


def _still_safe(settings: Dict[str, Any]) -> None:
    """Refuse to run gh again when its program or its files lie where a box can write by now.

    They did not when this box was started, but another folder may have been walled since.
    """
    from . import hostenv

    os.environ["WALLS_HOME"] = settings["walls_home"]       # the relay is started with an empty environment
    place = hostenv.checker(cwd=False)
    for what, path in settings["checked"].items():
        if place(path):
            raise SetupError(f"{what} lies in a folder a box can write to now")


def log_in(cfg: Dict[str, Any], environ: Dict[str, str]) -> bool:
    """Run ``gh auth login`` at the terminal; whether it says that it worked.

    For a configuration without obstacles only (`ghstate.look`): the gh is
    then one that no box can write.  The login is kept in gh's file and not
    in a keyring, which the relay could not read.
    """
    from . import hostenv

    source, _checked = login_source(cfg, environ)
    env = {**hostenv.build("git"), "GH_CONFIG_DIR": source["gh_config"]}
    try:
        return subprocess.run([source["gh"], "auth", "login", "--hostname", "github.com", "--git-protocol", "https",
                               "--web", "--insecure-storage"], cwd="/", env=env).returncode == 0
    except OSError:
        return False


def box_env(run_in_box: str) -> Dict[str, str]:
    """The variables a box with read-only GitHub gets (and a job's box does not)."""
    bundle = f"{run_in_box}/{BUNDLE_NAME}"
    env = {"SSL_CERT_FILE": bundle, "GIT_SSL_CAINFO": bundle, "REQUESTS_CA_BUNDLE": bundle,
           "CURL_CA_BUNDLE": bundle, "NODE_EXTRA_CA_CERTS": f"{run_in_box}/{CA_NAME}",
           "GH_TOKEN": DUMMY_TOKEN, "GH_NO_UPDATE_NOTIFIER": "1", "GH_TELEMETRY": "false",
           "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_COUNT": str(len(SSH_FORMS))}
    for i, form in enumerate(SSH_FORMS):
        env[f"GIT_CONFIG_KEY_{i}"] = "url.https://github.com/.insteadOf"
        env[f"GIT_CONFIG_VALUE_{i}"] = form
    return env


# --------------------------------------------------------------------------
# The rules
# --------------------------------------------------------------------------

def _bare_repo(repo: str) -> str:
    return repo[:-4] if repo.lower().endswith(".git") else repo


def check_target(target: str) -> Tuple[str, str]:
    """Split an origin-form request target into path and query, refusing odd forms.

    Raises
    ------
    Refusal
        For an absolute form, characters outside the plain set, encoded
        ``/``, ``.`` or ``\\``, ``.`` and ``..`` segments, ``//`` and ``;``.
    """
    if not target.startswith("/"):
        raise Refusal("only a path is taken as the target of a request")
    path, _, query = target.partition("?")
    if not _PATH_CHARS.match(path) or not _QUERY_CHARS.match(query):
        raise Refusal("the path has a character that is not taken")
    low = target.lower()
    if any(code in low for code in ("%2f", "%2e", "%5c", "%00")):
        raise Refusal("the path has an encoded '/', '.' or '\\'")
    if re.search(r"%(?![0-9a-fA-F]{2})", target):
        raise Refusal("the path has a '%' that is not an encoding")
    if "//" in path or any(seg in (".", "..") for seg in path.split("/")):
        raise Refusal("the path has an empty, '.' or '..' part")
    if "_method=" in query.lower():
        raise Refusal("_method is not taken")
    return path, query


@dataclass
class Decision:
    """What to do with a request that passed: whether to add the token, and how its body is handled."""

    token: bool
    #: ``none``, ``small`` (read whole, at most `MAX_BODY`), ``pack`` (streamed) or ``graphql``.
    body: str = "none"


#: What to do when the address of a release asset is not (or no longer) taken.
_AGAIN = "Start again from the github.com address of the release, which redirects to a new one."


def _outside(owner: str, name: str, scope: Scope) -> str:
    """Why a repository is refused and which setting would take it (one line: it is logged too)."""
    if scope.mode == "public":
        return ("github.read is 'public', which uses no login. To read a private repository, the user sets "
                "github.read on the host to 'own' (the repositories of their own account) or 'list' (with "
                f"'walls config add github.repos {owner}/{name}'), and starts a new box.")
    if scope.mode == "own":
        return (f"{owner}/{name} is outside github.read's scope: 'own' covers the repositories of the account "
                f"{scope.login} only, not those of an organization. To allow it, the user runs on the host "
                f"'walls config set github.read list' and 'walls config add github.repos {owner}/{name}', and "
                f"starts a new box. The list replaces 'own': add '{scope.login}/*' to keep those repositories.")
    return (f"{owner}/{name} is outside github.read's scope: it is not in github.repos. To allow it, the user "
            f"runs on the host 'walls config add github.repos {owner}/{name}' (with --global if the list is a "
            "global one: a folder's list replaces it), and starts a new box.")


def explain(host: str, path: str, status: int, token: bool, scope: Scope) -> Optional[Tuple[int, str]]:
    """walls' own status and reason in place of an answer of GitHub that would mislead, or None.

    Git takes a 401 as a question for a user name, which a box cannot answer.
    A private repository read without the login is a 401 for git and a 404
    elsewhere, as one that does not exist is.
    """
    if host == ASSETS:
        if status in (401, 403, 404, 410):
            return (403 if status == 401 else status), "the address of this release asset has expired. " + _AGAIN
        return None
    if token:
        if status == 401 and host == "github.com":
            return 403, ("GitHub did not accept the login of the host. The user checks it on the host with "
                         "'gh auth status' (or github.token_file), and starts a new box.")
        m = re.match(rf"/({_OWNER})/({_REPO})/releases/", path)
        if m and status == 404 and host == "github.com":
            return 404, ("GitHub did not find this release file. The files of a private repository's releases may "
                         f"not be given at this address; try 'gh release download -R {m[1]}/{m[2]}'.")
        return None
    prefix = "/repos" if host == "api.github.com" else ""
    m = re.match(rf"{prefix}/({_OWNER})/({_REPO})(?:/|$)", path)
    if not m or status not in (401, 404):
        return None
    return (403 if status == 401 else 404), (
        "GitHub did not find this, or it is private: it was asked for without the login"
        + (". " if scope.mode == "public" else " (github.public is on). ")
        + _outside(m[1], _bare_repo(m[2]), scope))


def raw_address(host: str, path: str, status: int, token: bool) -> Optional[str]:
    """Where a file GitHub did not find at ``github.com/OWNER/REPO/raw/...`` is asked for next, or None.

    That page takes no token, so a file of a private repository is a 404
    there.  The same file on `RAW` is read with the login.
    """
    m = re.fullmatch(rf"/({_OWNER})/({_REPO})/raw/(.+)", path)
    if not m or host != "github.com" or status != 404 or not token:
        return None
    return f"https://{RAW}/{m[1]}/{m[2]}/{m[3]}"


def decide(host: str, method: str, path: str, query: str, scope: Scope) -> Decision:
    """The rule for one request, from the host it was sent to, its method and target.

    Raises
    ------
    Refusal
        When no rule lets it through.
    """
    reading = method in ("GET", "HEAD")

    def repo(owner: str, name: str) -> bool:
        if scope.covers(owner, name):
            return True
        if scope.public:
            return False
        raise Refusal(_outside(owner, _bare_repo(name), scope))

    if host == "github.com":
        m = re.fullmatch(rf"/({_OWNER})/({_REPO})/info/refs", path)
        if m and method == "GET":
            if query != "service=git-upload-pack":
                raise Refusal("only git's fetch (service=git-upload-pack) is passed on")
            return Decision(repo(*m.groups()))
        m = re.fullmatch(rf"/({_OWNER})/({_REPO})/git-upload-pack", path)
        if m and method == "POST" and not query:
            return Decision(repo(*m.groups()), "pack")
        m = re.fullmatch(rf"/({_OWNER})/({_REPO})/(?:releases/(?:latest/)?download|archive|raw)/[^?]+", path)
        if m and reading:
            return Decision(repo(*m.groups()))
        raise Refusal("on github.com only git's fetch, release downloads, archives and raw files are passed on")
    if host == "codeload.github.com":
        m = re.fullmatch(rf"/({_OWNER})/({_REPO})(?:/[^?]*)?", path)
        if m and reading:
            return Decision(repo(*m.groups()))
        raise Refusal("on codeload.github.com only archives are passed on")
    if host == RAW:
        m = re.fullmatch(rf"/({_OWNER})/({_REPO})/[^?]+", path)
        if m and reading:
            return Decision(repo(*m.groups()))
        raise Refusal(f"on {RAW} only files of a repository are passed on")
    if host == "api.github.com":
        if scope.mode == "public" and path in ("/graphql", "/user"):
            raise Refusal("this needs a GitHub login, and github.read is 'public', which uses none. Most gh "
                          "commands need one; git, downloads and 'gh api repos/OWNER/REPO' do not. The user "
                          "sets github.read to 'own' or 'list' on the host to read with their login.")
        if path == "/graphql":
            if method != "POST" or query:
                raise Refusal("GraphQL is taken as a POST without a query string only")
            return Decision(True, "graphql")
        if not reading:
            raise Refusal(f"{method} on api.github.com is not passed on: only reading is")
        if path in ("/", "/user", "/rate_limit", "/meta"):
            return Decision(scope.mode != "public")
        secret = _SECRET_PAGES.match(unquote(path))
        if secret:
            raise Refusal(f"/repos/OWNER/REPO/{secret[1].lower()} is not passed on: it can hold secrets")
        m = re.fullmatch(rf"/repos/({_OWNER})/({_REPO})(?:/[^?]*)?", path)
        if m:
            return Decision(repo(*m.groups()))
        raise Refusal("on api.github.com only /repos/OWNER/REPO and a few paths about the login are passed on")
    raise Refusal("not a host walls reads for GitHub")


#: Pages of a repository on the API that can hold secrets: the addresses its webhooks call and what was
#: sent there, and the keys and passwords GitHub found in it.
_SECRET_PAGES = re.compile(r"/repos/[^/]+/[^/]+/(hooks|secret-scanning)(?![a-z0-9_-])", re.IGNORECASE)


def _no_duplicates(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise Refusal("the GraphQL request has a key twice")
        out[k] = v
    return out


def _no_constant(name: str) -> Any:
    raise Refusal("the GraphQL request has a number that is not one")


def _check_strings(value: Any) -> None:
    """Refuse strings that do not encode as UTF-8 (a lone surrogate), anywhere in *value*."""
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            try:
                v.encode("utf-8")
            except UnicodeEncodeError:
                raise Refusal("the GraphQL request has a string that is not text") from None
        elif isinstance(v, dict):
            stack.extend(v.keys())
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)


def check_media_type(value: str) -> None:
    """Accept ``application/json``, with ``charset=utf-8`` as the only parameter."""
    kind, *params = [p.strip() for p in value.split(";")]
    if kind.lower() != "application/json":
        raise Refusal("GraphQL is taken as application/json only")
    for p in params:
        name, _, val = p.partition("=")
        if name.strip().lower() != "charset" or val.strip().strip('"').lower() != "utf-8":
            raise Refusal("GraphQL is taken with no parameter but charset=utf-8")


def check_graphql(body: bytes) -> bytes:
    """Check a GraphQL request and return the bytes to send onward.

    The request is one JSON object with ``query`` and at most ``variables``
    and ``operationName``.  A query that contains ``mutation`` or
    ``subscription`` anywhere is refused: those words are how GraphQL names
    an operation that changes something, and they cannot be written another
    way.  So is one with `CLONE_TOKEN_FIELD`.  What is sent onward is the parsed object written out again, so
    GitHub reads exactly what was checked here.

    Raises
    ------
    Refusal
        For anything else.
    """
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal("the GraphQL request is not UTF-8") from None
    try:
        obj = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except RecursionError:
        raise Refusal("the GraphQL request is nested too deep") from None
    except ValueError:
        raise Refusal("the GraphQL request is not JSON") from None
    if not isinstance(obj, dict) or not obj.keys() <= {"query", "variables", "operationName"}:
        raise Refusal("the GraphQL request is not one object with query, variables and operationName")
    query = obj.get("query")
    if not isinstance(query, str):
        raise Refusal("the GraphQL request has no query")
    if not isinstance(obj.get("variables", {}), (dict, type(None))) or \
            not isinstance(obj.get("operationName", ""), (str, type(None))):
        raise Refusal("the GraphQL request has variables or operationName of the wrong kind")
    _check_strings(obj)
    if "mutation" in query or "subscription" in query:
        raise Refusal("GraphQL mutations and subscriptions are not passed on: only reading is")
    if CLONE_TOKEN_FIELD in query:
        raise Refusal(f"{CLONE_TOKEN_FIELD} is not passed on: it is a login")
    try:
        return json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    except (ValueError, RecursionError):
        raise Refusal("the GraphQL request cannot be written out again") from None


#: The field of a repository in which GitHub gives a token to clone it with, in GraphQL.
CLONE_TOKEN_FIELD = "tempCloneToken"
#: The same in the JSON of the API, up to its value, and the value.
_CLONE_TOKEN = re.compile(rb'("temp_clone_token"\s*:\s*")([^"]+)')
#: Bytes held back while an answer is searched: more than the field and a token are long.
_HELD_BACK = 4096
#: Answers of the API that are a file of the repository and not GitHub's own words about it.
_FILE_PAGES = re.compile(rf"/repos/{_OWNER}/{_REPO}/(?:contents|readme|git/blobs)(?:/|\Z)")


def without_clone_token(pieces: Iterable[bytes]) -> Iterator[bytes]:
    """The JSON of an answer with the value of each ``temp_clone_token`` written over with ``x``.

    The length stays what it was.  The end of what has come is held back,
    so that a token that comes in two pieces is found too.
    """
    held = b""
    for piece in pieces:
        held = _CLONE_TOKEN.sub(lambda m: m[1] + b"x" * len(m[2]), held + piece)
        if len(held) > _HELD_BACK:
            yield held[:-_HELD_BACK]
            held = held[-_HELD_BACK:]
    if held:
        yield held


# --------------------------------------------------------------------------
# HTTP from the box
# --------------------------------------------------------------------------

class Reader:
    """Buffered reading from a socket, with a deadline for the header and an idle limit after it."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.buf = b""

    def _more(self, timeout: float) -> None:
        self.sock.settimeout(max(timeout, 0.01))
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            raise Refusal("the request was not complete in time") from None
        if not chunk:
            raise ConnectionError("closed")
        self.buf += chunk

    def header(self, limit: int, deadline: float) -> bytes:
        end = time.monotonic() + deadline
        while b"\r\n\r\n" not in self.buf:
            if len(self.buf) > limit:
                raise Refusal("the request header is too long")
            left = end - time.monotonic()
            if left <= 0:
                raise Refusal("the request was not complete in time")
            self._more(left)
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        if len(head) > limit:
            raise Refusal("the request header is too long")
        return head

    def line(self, limit: int = 64) -> bytes:
        while b"\r\n" not in self.buf:
            if len(self.buf) > limit:
                raise Refusal("a chunk line is too long")
            self._more(IDLE)
        out, _, self.buf = self.buf.partition(b"\r\n")
        return out

    def exactly(self, n: int) -> Iterator[bytes]:
        """Yield *n* bytes in pieces."""
        while n > 0:
            if not self.buf:
                self._more(IDLE)
            piece, self.buf = self.buf[:n], self.buf[n:]
            n -= len(piece)
            yield piece


@dataclass
class Request:
    """A request of the box, read and checked as far as its header goes."""

    method: str
    target: str
    headers: Dict[str, str]


def parse_request(head: bytes) -> Request:
    """Read a request header strictly.

    Raises
    ------
    Refusal
        For anything that is not plain HTTP/1.1 (or 1.0): control bytes,
        non-ASCII, folded lines, a header twice, ``Upgrade``.
    """
    try:
        text = head.decode("ascii")
    except UnicodeDecodeError:
        raise Refusal("the request header is not ASCII") from None
    lines = text.split("\r\n")
    m = re.fullmatch(r"([A-Z]{1,16}) (\S{1,8000}) HTTP/1\.[01]", lines[0])
    if not m:
        raise Refusal("the request line cannot be read")
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if not line or line[0] in " \t":
            raise Refusal("a folded or empty header line is not taken")
        name, sep, value = line.partition(":")
        if not sep or not _TOKEN.match(name):
            raise Refusal("a header line cannot be read")
        value = value.strip(" \t")
        if re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value):
            raise Refusal("a header has a control character")
        low = name.lower()
        if low in headers:
            raise Refusal(f"the header {low} is given twice")
        headers[low] = value
    if "upgrade" in headers:
        raise Refusal("Upgrade is not taken")
    return Request(m.group(1), m.group(2), headers)


def body_kind(req: Request, decision: Decision) -> Tuple[Optional[int], bool]:
    """How the body of *req* comes: ``(content length or None, chunked)``.

    Raises
    ------
    Refusal
        For a body where none belongs, a transfer coding other than
        ``chunked``, both length and coding, ``Expect`` and
        ``Content-Encoding`` except on git's fetch.
    """
    h = req.headers
    te, cl = h.get("transfer-encoding"), h.get("content-length")
    pack = decision.body == "pack"
    if h.get("expect", "") not in ("",) and not (pack and h["expect"].lower() == "100-continue"):
        raise Refusal("Expect is not taken")
    if h.get("content-encoding") is not None and not (pack and h["content-encoding"] == "gzip"):
        raise Refusal("Content-Encoding is not taken")
    if te is not None and cl is not None:
        raise Refusal("a request with both Transfer-Encoding and Content-Length is not taken")
    if te is not None and te.lower() != "chunked":
        raise Refusal("only the transfer coding chunked is taken")
    if cl is not None and not re.fullmatch(r"[0-9]{1,12}", cl):
        raise Refusal("Content-Length cannot be read")
    length = int(cl) if cl is not None else None
    chunked = te is not None
    if decision.body == "none":
        if chunked or (length or 0) > 0:
            raise Refusal("a body is not taken with this request")
        return 0, False
    limit = MAX_PACK_BODY if pack else MAX_BODY
    if length is not None and length > limit:
        raise Refusal("the body is too large")
    if length is None and not chunked:
        return 0, False
    return length, chunked


def read_chunks(reader: Reader, limit: int) -> Iterator[bytes]:
    """Yield the data of a chunked body, refusing extensions, trailers and more than *limit* bytes."""
    total = 0
    while True:
        size_line = reader.line()
        if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size_line):
            raise Refusal("a chunk size cannot be read")
        size = int(size_line, 16)
        if size == 0:
            if reader.line() != b"":
                raise Refusal("trailers are not taken")
            return
        total += size
        if total > limit:
            raise Refusal("the body is too large")
        yield from reader.exactly(size)
        if reader.line() != b"":
            raise Refusal("a chunk does not end where its size says")


# --------------------------------------------------------------------------
# One intercepted connection
# --------------------------------------------------------------------------

def answer(conn: socket.socket, status: int, reason: str, host: str = "") -> None:
    """A refusal of walls' own over the TLS connection with the box.

    For the API it is JSON with a ``message``, as GitHub's own errors are: ``gh``
    then shows the reason.  Elsewhere it is plain text, which git shows.
    """
    text = f"walls: {reason}".encode("ascii", "replace").decode("ascii")
    api = host == "api.github.com"
    kind = "application/json; charset=utf-8" if api else "text/plain"
    body = ((json.dumps({"message": text}) if api else text) + "\n").encode("ascii")
    head = (f"HTTP/1.1 {status} walls relay\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n").encode("ascii")
    try:
        conn.settimeout(5)
        conn.sendall(head + body)
    except OSError:
        pass


def redirect(conn: socket.socket, address: str) -> None:
    """Send the box on to *address*, which is made of a checked path."""
    try:
        conn.settimeout(5)
        conn.sendall(f"HTTP/1.1 302 Found\r\nLocation: {address}\r\nContent-Length: 0\r\n"
                     "Connection: close\r\n\r\n".encode("ascii"))
    except OSError:
        pass


def _send_all(sock: socket.socket, data: bytes) -> None:
    sock.settimeout(IDLE)
    sock.sendall(data)


#: Response headers that are not passed back to the box.
_DROPPED_RESPONSE = ("connection", "keep-alive", "set-cookie", "proxy-authenticate", "proxy-connection")


def rewrite_response_header(head: bytes) -> bytes:
    """The response header for the box: hop headers and cookies dropped, ``Connection: close`` added."""
    lines = head.split(b"\r\n")
    kept = [lines[0]]
    for line in lines[1:]:
        name = line.split(b":", 1)[0].strip().lower().decode("latin-1")
        if name not in _DROPPED_RESPONSE:
            kept.append(line)
    kept.append(b"Connection: close")
    return b"\r\n".join(kept) + b"\r\n\r\n"


def build_request(req: Request, host: str, path: str, query: str, auth: Optional[str],
                  length: Optional[int], chunked: bool) -> bytes:
    """The request walls sends onward, from the parsed fields only."""
    target = path + ("?" + query if query else "")
    lines = [f"{req.method} {target} HTTP/1.1", f"Host: {host}"]
    for name in FORWARDED:
        if name in req.headers:
            lines.append(f"{name}: {req.headers[name]}")
    if "content-encoding" in req.headers:          # only on git's fetch, see body_kind
        lines.append(f"Content-Encoding: {req.headers['content-encoding']}")
    if auth:
        lines.append(f"Authorization: {auth}")
    if chunked:
        lines.append("Transfer-Encoding: chunked")
    elif length:
        lines.append(f"Content-Length: {length}")
    elif req.method == "POST":
        lines.append("Content-Length: 0")
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def authorization(host: str, token: str) -> str:
    """The ``Authorization`` value for *host*: Basic for git on github.com and codeload, a bearer for the API.

    Raw files take ``token``, the form in wide use for them.
    """
    if host == "api.github.com":
        return f"Bearer {token}"
    if host == RAW:
        return f"token {token}"
    return "Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")


def one_form(target: str) -> str:
    """*target* with its percent-encodings in one form: unreserved characters plain, the rest upper case.

    Programs rewrite the address of a redirect in this way (requests does).
    """
    def one(m: "re.Match[str]") -> str:
        char = chr(int(m[1], 16))
        return char if re.match(r"[A-Za-z0-9._~-]", char) else m[0].upper()

    return re.sub(r"%([0-9A-Fa-f]{2})", one, target)


#: The API's addresses for the log of a job, of a run and of one attempt of a run, and for an artifact.
_STORED_PATH = re.compile(rf"/repos/{_OWNER}/{_REPO}/actions/(?:artifacts/[0-9]+/zip"
                          r"|(?:jobs/[0-9]+|runs/[0-9]+(?:/attempts/[0-9]+)?)/logs)")
#: Where GitHub keeps them.  The storage accounts are numbered, and which one it is differs by run.
_STORE_HOST = re.compile(r"productionresultssa[0-9]{1,4}\.blob\.core\.windows\.net"
                         r"|[a-z0-9-]{1,63}\.actions\.githubusercontent\.com")


def location(head: bytes) -> Optional[Tuple[str, str]]:
    """The host and target a redirect in the response header *head* leads to, or None.

    None also for an address that is not plain https on the default port,
    or is given twice, too long or not visible ASCII.
    """
    if not re.match(rb"HTTP/1\.[01] 30[12378]", head):
        return None
    found = re.findall(rb"(?im)^location:[ \t]*([^\r\n]*?)[ \t]*\r?$", head)
    m = re.fullmatch(rb"https://([A-Za-z0-9.-]+)(/[!-\"$-~]*)", found[0]) if len(found) == 1 else None      # no '#'
    if not m or len(m[2]) > MAX_ASSET:
        return None
    return m[1].decode("ascii").lower(), m[2].decode("ascii")


def store_address(head: bytes) -> Optional[Tuple[str, str]]:
    """The host and target *head* redirects to, when that is a storage host of Actions (`_STORE_HOST`), or None."""
    found = location(head)
    return found if found and _STORE_HOST.fullmatch(found[0]) else None


class Assets:
    """The addresses of release assets that GitHub redirected this box to.

    They name no repository and are signed for a few minutes.  A box gets
    one from github.com or the API, for a repository it may read; only
    those are passed on.  When there are `MAX_ASSETS` the oldest is dropped.
    """

    def __init__(self) -> None:
        self._known: "OrderedDict[str, str]" = OrderedDict()
        self._lock = threading.Lock()           # each connection of the box has a thread of its own

    def learn(self, host: str, path: str, head: bytes) -> None:
        """Remember the address in *head*, GitHub's answer to a request for *path* on *host*."""
        asked = {"github.com": rf"/{_OWNER}/{_REPO}/releases/download/.+",
                 "api.github.com": rf"/repos/{_OWNER}/{_REPO}/releases/assets/[0-9]+"}.get(host)
        found = location(head)
        if not asked or not re.fullmatch(asked, path) or not found or found[0] != ASSETS:
            return
        text = found[1]
        with self._lock:
            self._known.pop(one_form(text), None)
            self._known[one_form(text)] = text
            while len(self._known) > MAX_ASSETS:
                self._known.popitem(last=False)

    def find(self, target: str) -> str:
        """The remembered address *target* stands for, as GitHub wrote it.

        Raises
        ------
        Refusal
            When GitHub did not redirect this box to it.
        """
        with self._lock:
            known = self._known.get(one_form(target))
        if known is None:
            raise Refusal(f"on {ASSETS} only an address that GitHub redirected this box to is passed on. " + _AGAIN)
        return known


@dataclass
class GitHub:
    """What the relay needs for read-only GitHub.

    Parameters
    ----------
    scope
        See `Scope`.
    token
        The token; it never leaves this process except to GitHub.  Empty with ``public``.
    server
        The TLS context the box's connections are ended with.
    onward
        Opens a TCP connection to ``(host, port)`` the way the relay does
        (through the site's proxy or directly).
    client
        The TLS context for GitHub itself (the host's CAs).
    note
        Records a refusal: ``(target, status, reason)``.
    renew
        Reads the token anew.  A login of gh can be one that expires after
        some hours: gh then replaces it, and the old one is revoked.  None
        when there is nothing to read anew.
    """

    scope: Scope
    token: str
    server: ssl.SSLContext
    onward: Callable[[str, int], Tuple[socket.socket, bytes]]
    client: ssl.SSLContext = field(default_factory=ssl.create_default_context)
    note: Callable[[str, int, str], None] = lambda target, status, reason: None
    assets: Assets = field(default_factory=Assets)
    renew: Optional[Callable[[], str]] = None
    _read_at: float = field(default_factory=time.monotonic)
    _renewing: threading.Lock = field(default_factory=threading.Lock)

    def _current(self) -> str:
        """The token to use now: read anew when it was last read `RENEW_AFTER` seconds ago or more."""
        if self.renew and time.monotonic() - self._read_at >= RENEW_AFTER and self._renewing.acquire(blocking=False):
            try:                            # others go on with the one there is meanwhile
                self._read()
            finally:
                self._renewing.release()
        return self.token

    def _renewed(self, refused: str) -> bool:
        """After GitHub did not accept the token *refused*: whether there is another one now."""
        if not self.renew:
            return False
        with self._renewing:
            if self.token == refused:
                self._read()
        return self.token != refused

    def _read(self) -> None:
        """Read the token anew, and take it if it is another one of the same account."""
        assert self.renew is not None
        try:
            found = self.renew()
            if found != self.token:
                login = fetch_login(found, self.onward)
                if login.lower() != self.scope.login.lower():
                    raise SetupError(f"gh is logged in as {login} now, and not as {self.scope.login}")
                self.token = found
        except Exception as exc:            # the old one may still do; if not, GitHub's refusal is passed on
            said = str(exc) if isinstance(exc, SetupError) else type(exc).__name__
            self.note("github.com:443", 401, f"the GitHub login could not be read anew: {said}")
        self._read_at = time.monotonic()

    def handle(self, conn: socket.socket, host: str) -> None:
        """Serve one connection of the box to *host* (already answered 200 to its CONNECT)."""
        try:
            tls = self.server.wrap_socket(conn, server_side=True, do_handshake_on_connect=False)
            tls.settimeout(HEADER_DEADLINE)
            tls.do_handshake()
        except (OSError, ssl.SSLError):
            return
        try:
            self._one(tls, host)
        except (OSError, ssl.SSLError, ConnectionError):
            pass
        finally:
            try:
                tls.settimeout(1)
                tls.unwrap()                # close_notify: the box reads a clean end, not a broken pipe
            except (OSError, ssl.SSLError, ValueError):
                pass
            try:
                tls.close()
            except OSError:
                pass

    def _one(self, tls: ssl.SSLSocket, host: str) -> None:
        reader = Reader(tls)
        path = ""
        try:
            req = parse_request(reader.header(MAX_HEADER, HEADER_DEADLINE))
            if host == ASSETS:
                path = req.target.partition("?")[0]         # what follows is a signature: not for the log
                if req.method not in ("GET", "HEAD"):
                    raise Refusal(f"{req.method} on {ASSETS} is not passed on: only reading is")
                path, _, query = self.assets.find(req.target).partition("?")
                decision = Decision(False)
            else:
                path, query = check_target(req.target)
                decision = decide(host, req.method, path, query, self.scope)
                if host == RAW:
                    query = ""              # a token of another's making: the relay adds the login where it may
            if decision.token and not self.token:
                raise Refusal("this needs a GitHub login, and there is none")
            length, chunked = body_kind(req, decision)
            if decision.body == "graphql":
                check_media_type(req.headers.get("content-type", ""))
        except Refusal as exc:
            shown = path if _PATH_CHARS.match(path or "") else ""
            self.note(f"{host}:443", 403, f"{shown[:200]}: {exc}" if shown else str(exc))
            answer(tls, 403, str(exc), host)
            return
        token = self._current() if decision.token else ""
        searched = (decision.token and host == "api.github.com" and path.startswith("/repos/")
                    and not _FILE_PAGES.match(path))
        if searched:                        # the answer is read for a token: whole, and not packed
            req.headers["accept-encoding"] = "identity"
            for name in ("range", "if-range"):
                req.headers.pop(name, None)
        body: Optional[bytes] = None
        try:
            if decision.body in ("small", "graphql"):
                data = b"".join(read_chunks(reader, MAX_BODY) if chunked else reader.exactly(length or 0))
                body = check_graphql(data) if decision.body == "graphql" else data
                length, chunked = len(body), False
        except Refusal as exc:
            self.note(f"{host}:443", 403, f"{path[:200]}: {exc}")
            answer(tls, 403, str(exc), host)
            return
        if decision.body == "pack" and req.headers.get("expect", "").lower() == "100-continue":
            _send_all(tls, b"HTTP/1.1 100 Continue\r\n\r\n")
        # what the box sent is all here: it can be sent once more, if the token was replaced meanwhile
        whole = body is not None or (decision.body != "pack" and not length and not chunked)
        while True:
            try:
                up = self._dial(host)
            except Refusal as exc:
                answer(tls, 502, str(exc), host)
                return
            try:
                auth = authorization(host, token) if token else None
                _send_all(up, build_request(req, host, path, query, auth, length, chunked))
                if body is not None:
                    if body:
                        _send_all(up, body)
                elif decision.body == "pack":
                    if chunked:
                        for piece in read_chunks(reader, MAX_PACK_BODY):
                            _send_all(up, b"%x\r\n%s\r\n" % (len(piece), piece))
                        _send_all(up, b"0\r\n\r\n")
                    else:
                        for piece in reader.exactly(length or 0):
                            _send_all(up, piece)
                if not self._response(up, tls, host, path, decision.token, req.method, searched,
                                      refused=token if whole else ""):
                    return
            except Refusal as exc:
                self.note(f"{host}:443", 403, f"{path[:200]}: {exc}")
                return
            finally:
                try:
                    up.close()
                except OSError:
                    pass
            token, whole = self.token, False                # once more, and no further

    def _dial(self, host: str) -> ssl.SSLSocket:
        """A verified TLS connection to *host*; raises `Refusal` with the reason when there is none."""
        try:
            raw, first = self.onward(host, 443)
        except Exception:
            raise Refusal("GitHub could not be reached") from None
        try:
            up = self.client.wrap_socket(raw, server_side=False, server_hostname=host,
                                         do_handshake_on_connect=False)
            if first:
                raise OSError("the proxy sent bytes before TLS")
            up.settimeout(60)
            up.do_handshake()
        except (OSError, ssl.SSLError):
            raw.close()
            raise Refusal("the TLS connection to GitHub could not be made or verified") from None
        return up

    def _stored(self, tls: ssl.SSLSocket, host: str, path: str, method: str, address: Tuple[str, str]) -> None:
        """Answer a request for a log or an artifact with what is at *address*, where GitHub redirected to.

        The storage gets the address GitHub signed and nothing of the box
        or of the login.  The box gets the file as the answer of the API.
        """
        status, reason = 502, "GitHub redirected too often on the way to this"
        for _ in range(MAX_STORE_HOPS):
            storage, target = address
            try:
                up = self._dial(storage)
            except Refusal:
                reason = f"{storage}, where GitHub keeps this, could not be reached"
                break
            with up:
                _send_all(up, (f"{method} {target} HTTP/1.1\r\nHost: {storage}\r\nUser-Agent: walls\r\n"
                               "Accept: */*\r\nConnection: close\r\n\r\n").encode("ascii"))
                reader = Reader(up)
                head = self._head(reader)
                if head is None:
                    reason = f"{storage}, where GitHub keeps this, did not answer"
                    break
                if re.match(rb"HTTP/1\.[01] 200", head):
                    self._stream(reader, tls, head)
                    return
                onward = store_address(head)
                if onward is None:
                    got = re.match(rb"HTTP/1\.[01] ([0-9]{3})", head)
                    said = int(got[1]) if got else 0
                    status = said if said in (404, 410) else 502
                    reason = f"{storage}, where GitHub keeps this, answered {said} instead of the file"
                    break
                address = onward
        self.note(f"{host}:443", status, f"{path[:200]}: {reason}")
        answer(tls, status, reason, host)

    @staticmethod
    def _head(reader: Reader) -> Optional[bytes]:
        """The header of the final answer (an interim one is not passed on), or None."""
        while True:
            try:
                head = reader.header(MAX_RESPONSE_HEADER, IDLE)
            except (Refusal, OSError):
                return None
            if not re.match(rb"HTTP/1\.[01] 1[0-9][0-9]", head):
                return head

    @staticmethod
    def _stream(reader: Reader, tls: ssl.SSLSocket, head: bytes) -> None:
        """Pass an answer on to the box: *head* rewritten, then the body as it comes."""
        _send_all(tls, rewrite_response_header(head))
        if reader.buf:
            _send_all(tls, reader.buf)
        reader.sock.settimeout(IDLE)
        while True:
            try:
                data = reader.sock.recv(65536)
            except socket.timeout:
                return
            if not data:
                return
            _send_all(tls, data)

    def _response(self, up: ssl.SSLSocket, tls: ssl.SSLSocket, host: str, path: str, token: bool,
                  method: str, searched: bool = False, refused: str = "") -> bool:
        """Pass GitHub's answer back, streamed, with its header rewritten.

        With *searched* a token to clone with is taken out of it (`without_clone_token`).

        *refused* is the token that was sent, when the request can be sent
        again: on a 401 it is read anew, and with another one nothing is
        answered and the return value is True.
        """
        reader = Reader(up)
        head = self._head(reader)
        if head is None:
            return False
        if host == "api.github.com" and _STORED_PATH.fullmatch(path):
            address = store_address(head)   # another host than those known is left to the box, and its list
            if address:
                self._stored(tls, host, path, method, address)
                return False
        if refused and re.match(rb"HTTP/1\.[01] 401", head) and self._renewed(refused):
            return True
        self.assets.learn(host, path, head)             # before the box can follow the redirect
        got = re.match(rb"HTTP/1\.[01] ([0-9]{3})", head)
        onward = raw_address(host, path, int(got[1]), token) if got else None
        if onward:
            redirect(tls, onward)
            return False
        own = explain(host, path, int(got[1]), token, self.scope) if got else None
        if own:
            self.note(f"{host}:443", own[0], f"{path[:200]}: {own[1]}")
            answer(tls, own[0], own[1], host)
            return False
        if searched and method != "HEAD" and got and got[1].startswith(b"2") and got[1] != b"204":
            self._searched(reader, tls, host, path, head)
            return False
        self._stream(reader, tls, head)
        return False

    def _searched(self, reader: Reader, tls: ssl.SSLSocket, host: str, path: str, head: bytes) -> None:
        """Pass an answer of the API on without a token to clone with; one that cannot be read is not passed on."""
        fields = {name.strip().lower(): value.strip().lower() for name, _, value in
                  (line.partition(b":") for line in head.split(b"\r\n")[1:])}
        coding, length = fields.get(b"transfer-encoding"), fields.get(b"content-length")
        if fields.get(b"content-encoding", b"identity") != b"identity" or coding not in (None, b"chunked") or (
                length is not None and not re.fullmatch(rb"[0-9]{1,15}", length)):
            reason = "GitHub's answer came in a form walls does not read"
            self.note(f"{host}:443", 502, f"{path[:200]}: {reason}")
            answer(tls, 502, reason, host)
            return
        _send_all(tls, rewrite_response_header(head))
        if coding:
            for piece in without_clone_token(self._chunked(reader)):
                _send_all(tls, b"%x\r\n%s\r\n" % (len(piece), piece))
            _send_all(tls, b"0\r\n\r\n")
        else:
            for piece in without_clone_token(reader.exactly(int(length)) if length else self._rest(reader)):
                _send_all(tls, piece)

    @staticmethod
    def _chunked(reader: Reader) -> Iterator[bytes]:
        """The data of GitHub's chunked answer, of any length; extensions and trailers are passed over."""
        while True:
            size_line = reader.line(4096).split(b";")[0].strip()
            if not re.fullmatch(rb"[0-9a-fA-F]{1,12}", size_line):
                raise ConnectionError("a chunk size cannot be read")
            size = int(size_line, 16)
            if size == 0:
                return
            yield from reader.exactly(size)
            reader.line(4096)

    @staticmethod
    def _rest(reader: Reader) -> Iterator[bytes]:
        """What comes until GitHub closes the connection."""
        while True:
            if reader.buf:
                piece, reader.buf = reader.buf, b""
                yield piece
            try:
                reader._more(IDLE)
            except (ConnectionError, ssl.SSLError):
                return


# --------------------------------------------------------------------------
# Setting up in the relay process: CA, token, login
# --------------------------------------------------------------------------

OPENSSL = "/usr/bin/openssl"


def _openssl(args: List[str], cwd: str) -> None:
    proc = subprocess.run([OPENSSL, *args], cwd=cwd, env={}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
    if proc.returncode != 0:
        said = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        raise SetupError(f"openssl could not make the certificates for read-only GitHub ({said[0][:200]})")


def make_certificates(keys: Path, run: Path) -> ssl.SSLContext:
    """Make this box's CA and one certificate for the hosts in `INTERCEPTED`; return the server context.

    The CA is limited to GitHub's names (name constraints).  Its key is
    deleted once the certificate is signed, and the certificate's key once
    it is loaded, so neither is left on disk.  The CA, and a bundle of the
    host's CAs with it, are written to *run*, which the box sees.
    """
    keys.mkdir(mode=0o700, exist_ok=True)
    names = ",".join(f"permitted;DNS:{h}" for h in INTERCEPTED)
    san = ",".join(f"DNS:{h}" for h in INTERCEPTED)
    (keys / "leaf.ext").write_text(f"subjectAltName={san}\nextendedKeyUsage=serverAuth\n"
                                   "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n")
    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    try:
        _openssl(["req", "-x509", *curve, "-keyout", "ca.key", "-out", "ca.pem", "-days", "30",
                  "-subj", "/CN=walls relay CA for one box",
                  "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                  "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                  "-addext", f"nameConstraints=critical,{names}"], str(keys))
        _openssl(["req", "-new", *curve, "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=github.com"],
                 str(keys))
        _openssl(["x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
                  "-days", "30", "-extfile", "leaf.ext", "-out", "leaf.pem"], str(keys))
    finally:
        for name in ("ca.key", "leaf.csr", "ca.srl", "leaf.ext"):
            try:
                os.unlink(keys / name)
            except OSError:
                pass
    ca = (keys / "ca.pem").read_text()
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    server.set_alpn_protocols(["http/1.1"])
    try:
        server.load_cert_chain(str(keys / "leaf.pem"), str(keys / "leaf.key"))
    finally:
        try:
            os.unlink(keys / "leaf.key")
        except OSError:
            pass
    (run / CA_NAME).write_text(ca)
    (run / BUNDLE_NAME).write_text(host_bundle() + "\n" + ca)
    for name in (CA_NAME, BUNDLE_NAME):
        os.chmod(run / name, 0o644)
    return server


def host_bundle() -> str:
    """The host's CA certificates, as one PEM text."""
    return Path(host_bundle_path()).read_text()


def host_bundle_path() -> str:
    """The file that holds the host's CA certificates."""
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile, "/etc/pki/tls/certs/ca-bundle.crt",
                      "/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem"):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.R_OK):
            return candidate
    raise SetupError("the host's CA certificates were not found, so a CA bundle for the box cannot be made")


def read_token(settings: Dict[str, Any]) -> str:
    """The token: from ``github.token_file``, or from ``gh auth token`` run with an empty environment."""
    if settings.get("token_file"):
        text = Path(settings["token_file"]).read_text().strip()
    else:
        env = {"HOME": settings["home"], "GH_CONFIG_DIR": settings["gh_config"], "PATH": "/usr/bin:/bin",
               **settings.get("proxies", {})}            # gh may have to replace a login that expires
        try:
            proc = subprocess.run([settings["gh"], "auth", "token", "--hostname", "github.com"], cwd="/", env=env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=GH_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            raise SetupError("gh did not give the GitHub login (gh auth token)") from None
        if proc.returncode != 0:
            raise SetupError("gh has no GitHub login for github.com on this host, or keeps it in a keyring walls "
                             "cannot reach. Run 'walls claude prepare' in your clone, or 'gh auth login --insecure-storage', or set "
                             "github.token_file. To start without GitHub: 'walls config set github.read off'.")
        text = proc.stdout.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", text):
        raise SetupError("the GitHub token found does not look like one")
    return text


def fetch_login(token: str, onward: Callable[[str, int], Tuple[socket.socket, bytes]]) -> str:
    """The login of *token*, asked of ``api.github.com/user``."""
    raw, _first = onward("api.github.com", 443)
    ctx = ssl.create_default_context()
    with ctx.wrap_socket(raw, server_hostname="api.github.com") as up:
        up.settimeout(30)
        up.sendall((f"GET /user HTTP/1.1\r\nHost: api.github.com\r\nAuthorization: Bearer {token}\r\n"
                    "User-Agent: walls\r\nAccept: application/vnd.github+json\r\nConnection: close\r\n\r\n")
                   .encode("ascii"))
        data = b""
        while len(data) < (1 << 20):
            chunk = up.recv(65536)
            if not chunk:
                break
            data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    if not re.match(rb"HTTP/1\.[01] 200", head):
        status = head.split(b"\r\n", 1)[0][:40].decode("ascii", "replace")
        raise SetupError(f"GitHub did not accept the token ({status})")
    if re.search(rb"(?im)^transfer-encoding:\s*chunked", head):
        body = b"".join(_dechunk(body))
    try:
        login = json.loads(body)["login"]
    except (ValueError, KeyError, TypeError):
        raise SetupError("GitHub's answer about the token could not be read") from None
    if not isinstance(login, str) or not re.fullmatch(_OWNER, login):
        raise SetupError("GitHub's answer about the token could not be read")
    return login


def _dechunk(data: bytes) -> Iterator[bytes]:
    while data:
        size_line, _, data = data.partition(b"\r\n")
        size = int(size_line.split(b";")[0] or b"0", 16)
        if size == 0:
            return
        yield data[:size]
        data = data[size + 2:]


def setup(settings: Dict[str, Any], folder: Path, onward: Callable[[str, int], Tuple[socket.socket, bytes]],
          note: Callable[[str, int, str], None]) -> GitHub:
    """Everything the relay does at start for read-only GitHub; raises `SetupError` with the reason."""
    if settings["mode"] == "public":            # no token: gh is not run, and GitHub is not asked who it is
        return GitHub(Scope("public", "", public=True), "", make_certificates(folder / "keys", folder / "run"),
                      onward, note=note)
    token = read_token(settings)
    login = fetch_login(token, onward)
    expected = settings.get("login", "")
    if not expected:
        raise SetupError(f"github.read is on, but github.login is not set. The GitHub login on this host is "
                         f"{login}; if that is the account boxes should read with, run "
                         f"'walls config set github.login {login} --global'.")
    if login.lower() != expected.lower():
        raise SetupError(f"github.read is on, and github.login is {expected}, but the GitHub login on this "
                         f"host is {login}. Correct github.login, or log in to gh as {expected}.")
    server = make_certificates(folder / "keys", folder / "run")
    scope = Scope(settings["mode"], login, list(settings.get("repos", [])), bool(settings.get("public")))

    def renew() -> str:
        _still_safe(settings)
        return read_token(settings)

    return GitHub(scope, token, server, onward, note=note, renew=renew if settings.get("checked") else None)


def harden() -> None:
    """No core file and no ptrace for the process that holds the token."""
    import resource

    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError):
        pass
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(4, 0, 0, 0, 0)       # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        pass
