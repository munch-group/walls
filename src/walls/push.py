"""Push branches and tags from a walled repository without running git in it.

A box, and every job it submits, can write ``.git/config`` and ``.git/hooks``
of the repository in the walled folder, and git runs the commands those name.
``walls push`` therefore never runs git in that repository. It keeps a bare
"push clone" under ``~/.walls/push``, where no box can write, copies a branch
into it with a ``file://`` fetch, shows what would be pushed, asks, and pushes
from there.

The fetch is safe because it is served by ``git upload-pack``, the one part of
git that is meant to be run on a repository somebody else controls: it honours
neither that repository's hooks nor the settings in it that name commands.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import config as C
from . import gitsettings, hostenv, walled

#: Paths whose change is worth a second look before it reaches the remote:
#: they are run or obeyed by GitHub, by an editor, or by a tool on entering
#: the folder. Matched against every part of a changed path.
SENSITIVE_PARTS = (".github", ".gitlab-ci.yml", ".claude", ".vscode", ".idea", ".devcontainer",
                   ".envrc", ".gitmodules", ".gitattributes", ".pre-commit-config.yaml", ".mcp.json",
                   # folders and files that git hooks are kept in, or set up from
                   ".githooks", ".git-hooks", "githooks", "git-hooks", ".husky", ".lefthook",
                   ".lefthook.yml", "lefthook.yml")

#: The shortest commit prefix accepted as "the commit I expect".
MIN_EXPECT = 7

#: How many changed files `walls push` prints before "and N more".
FILES_SHOWN = 50

#: How much of git's own words is shown when a fetch is refused.
REASON_SHOWN = 300

#: Where a fetched branch is kept in the push clone.
FETCHED = "refs/walled/"

#: Where the commit of a submodule is kept in the submodule's push clone.
FETCHED_SUBMODULE = "refs/walled-submodule/at"

#: Where a fetched tag is kept in the push clone, one at a time.
FETCHED_TAG = "refs/walled-tag/at"

#: How many lines of a tag's message `walls push` prints.
TAG_LINES_SHOWN = 20

#: How much of a submodule's ``.git`` file is read.
GITFILE_READ = 4096

#: How many folders of objects, naming each other in their ``alternates``, are looked at.
MAX_ALTERNATES = 50

_GIT_ENV_DROPPED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_COMMON_DIR",
                    "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_PARAMETERS", "GIT_EXEC_PATH", "GIT_EXTERNAL_DIFF")


class PushError(Exception):
    """Something that stops a push, with a message for the user."""


class OtherRemote(PushError):
    """A push clone is there already and pushes to another address than the one asked for."""

    def __init__(self, clone: Path, current: str, wanted: str) -> None:
        super().__init__(f"{clone} pushes to {printable(current)}, not to {printable(wanted)}; "
                         "nothing changed")
        self.clone = clone
        #: The address the push clone has now.
        self.current = current
        self.wanted = wanted


@dataclass
class Commit:
    """One commit to be pushed, as text that is safe to print."""

    short: str
    subject: str
    author: str
    date: str


@dataclass
class Review:
    """What a push of one branch would send."""

    branch: str
    tip: str
    url: str
    #: The remote branch's commit, or None if the branch is new there.
    remote_tip: Optional[str]
    commits: List[Commit] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    sensitive: List[str] = field(default_factory=list)
    stat: str = ""
    #: For a submodule: its path in the walled repository.  Empty for the repository itself.
    path: str = ""
    #: The push clone this is pushed from.
    clone: Optional[Path] = None
    #: Submodules whose commit the remote of each lacks, to be pushed before the branch.
    submodules: List["Review"] = field(default_factory=list)
    #: Submodules the new commits move, as (path, commit), that have no push clone.
    left_out: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def up_to_date(self) -> bool:
        """True if the remote branch is already at this commit."""
        return self.remote_tip == self.tip

    @property
    def nothing_to_push(self) -> bool:
        """True if neither the branch nor a submodule has a commit the remotes lack."""
        return self.up_to_date and not self.submodules


@dataclass
class Tag:
    """What a push of one tag would send."""

    name: str
    #: What the tag names: a tag object, or for a tag without a message the commit itself.
    object: str
    #: The commit it leads to.
    commit: Commit
    url: str
    #: True if the remote has this very tag already.
    on_remote: bool
    #: Who made it and what it says; empty for a tag without a message.
    tagger: str = ""
    message: List[str] = field(default_factory=list)
    #: Files in the commit that a new tag can set off on the remote.
    automation: List[str] = field(default_factory=list)


def printable(text: str) -> str:
    """*text* with everything a terminal could act on replaced by ``?``.

    Commit messages, author names and file names come from the box.
    """
    return "".join(c if c.isprintable() else "?" for c in text)


def push_root() -> Path:
    """Return the folder that holds the push clones."""
    return C.walls_home() / "push"


def clone_path_of(key: str) -> Path:
    """Return where the push clone of the walled folder with the key *key* is kept (also when the folder is gone)."""
    digest = hashlib.sha1(key.encode()).hexdigest()[:8]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(key)) or "repo"
    return push_root() / f"{name}-{digest}.git"


def clone_path(folder: os.PathLike | str) -> Path:
    """Return where the push clone of the repository in *folder* is kept."""
    return clone_path_of(C.folder_key(folder))


def submodule_clone_path_of(key: str, path: str) -> Path:
    """Return where the push clone of the submodule at *path* is kept, for the walled folder with the key *key*."""
    digest = hashlib.sha1(f"{key}\0{path}".encode("utf-8", "surrogateescape")).hexdigest()[:8]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", f"{os.path.basename(key)}-{path}") or "repo"
    return push_root() / f"{name[:80]}-{digest}.git"


def submodule_clone_path(folder: os.PathLike | str, path: str) -> Path:
    """Return where the push clone of the submodule at *path* of the repository in *folder* is kept."""
    return submodule_clone_path_of(C.folder_key(folder), path)


def submodules_set_up(clone: Path) -> List[str]:
    """The paths of the submodules that the main push clone *clone* has push clones for."""
    return list(dict.fromkeys(_setting(clone, "walls.submodule", every=True)))


def set_source(clone: Path, key: str) -> None:
    """Write into the push clone *clone* that it belongs to the walled folder with the key *key*."""
    _git(clone, "config", "walls.source", key)


def _within(path: str, parent: str) -> bool:
    """True if *path* is *parent* or lies inside it."""
    return os.path.commonpath([path, parent]) == parent


def _git_program() -> str:
    """The git to run: one that no box can have put on ``PATH`` (`walls.hostenv`)."""
    try:
        return hostenv.find("git")
    except hostenv.HostProgramError as exc:
        raise PushError(str(exc)) from exc


def _git_env() -> dict:
    """The environment for git: built from a list of what git and its helpers need.

    ``GIT_SSH_COMMAND``, ``GIT_CONFIG_*`` and the like are not on it, and
    ``PATH`` has no entry a box can write: git runs ``ssh``, credential
    helpers and ``gpg`` by name.

    Raises
    ------
    PushError
        If a box can write the user's git settings (`walls.gitsettings`).
    """
    env = {k: v for k, v in hostenv.build("git").items() if k not in _GIT_ENV_DROPPED}
    # the walled repository may name a "promisor" remote: git never fetches from it for walls
    env["GIT_NO_LAZY_FETCH"] = "1"
    env.update(hostenv.GIT_NO_TRACE)
    _check_settings(env)
    return env


#: The surroundings `_check_settings` has found to be in order in this process.
_SETTINGS_CHECKED: set = set()


def _check_settings(env: dict) -> None:
    """Refuse to run git under settings a box can write: they name programs, and git runs them."""
    key = (env.get("HOME"), env.get("XDG_CONFIG_HOME"), os.getcwd(), str(C.walls_home()))
    if key in _SETTINGS_CHECKED:
        return
    try:
        # the current folder counts as one a box can write, unless the home folder lies in it:
        # 'walls moved' and 'walls prune' are run from anywhere
        home = os.path.realpath(env["HOME"])
        found = gitsettings.exposed(_git_program(), env,
                                    hostenv.checker(cwd=not walled.is_within(home, os.path.realpath(os.getcwd()))))
    except gitsettings.Unreadable as exc:
        raise PushError(f"walls could not check your git settings: {exc}") from exc
    if found:
        raise PushError(
            "a box could make git run a program here. " + "; ".join(e.said for e in found[:5])
            + ". git reads this on the host with your keys and login. Keep it where no box can write: copy it "
            "to another place and change the line that names it, or put a copy where the link is. If no box is "
            "to write there any more and you have looked at what is in it: walls config walled --drop DIR")
    _SETTINGS_CHECKED.add(key)


#: The security release of May 2024 (CVE-2024-32002, -32004, -32020, -32021,
#: -32465: code of a local repository run by the git that clones it), by
#: its release notes: 2.45.1, and the maintenance releases below for older
#: lines.  walls fetches from a repository a box writes, so it asks for one
#: of these or newer.
_GIT_FIXED = {(2, 39): 4, (2, 40): 2, (2, 41): 1, (2, 42): 2, (2, 43): 4, (2, 44): 1, (2, 45): 1}


def git_version(text: str) -> Optional[Tuple[int, int, int]]:
    """The version in the output of ``git --version``, or None if it cannot be read."""
    m = re.search(r"git version (\d+)\.(\d+)(?:\.(\d+))?", text)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def git_is_fixed(version: Tuple[int, int, int]) -> bool:
    """Whether *version* has the fixes of the security release of May 2024."""
    line = version[:2]
    if line > (2, 45):
        return True
    return line in _GIT_FIXED and version[2] >= _GIT_FIXED[line]


def check_git() -> None:
    """Refuse a git without the fixes of May 2024.

    Raises
    ------
    PushError
    """
    proc = subprocess.run([_git_program(), "--version"], env=_git_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, errors="replace")
    version = git_version(proc.stdout)
    if version is not None and git_is_fixed(version):
        return
    shown = ".".join(map(str, version)) if version else printable(proc.stdout.strip()[:60]) or "unknown"
    raise PushError(
        f"git here is version {shown}. walls push fetches from a repository that a box writes, and git "
        "before the security release of May 2024 (2.45.1, or 2.39.4, 2.40.2, 2.41.1, 2.42.2, 2.43.4, 2.44.1) "
        "can be made to run code from such a repository. Put a newer git first on your PATH (conda and pixi "
        "have one).")


def _git(clone: Path, *args: str, check: bool = True, quiet: bool = False,
         cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    """Run git on the push clone, never in the folder walls was started from.

    The working directory is the push clone and the repository is named
    explicitly, so git does not go looking for one and cannot find the walled
    repository. Variables that would point git elsewhere are dropped.
    """
    proc = subprocess.run([_git_program(), f"--git-dir={clone}", *args], cwd=str(cwd or clone), env=_git_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE if quiet else None,
                          text=True, errors="replace")
    if check and proc.returncode != 0:
        raise PushError(f"git {args[0]} failed" + (f": {printable(proc.stderr.strip())}" if quiet and proc.stderr else ""))
    return proc


def _resolve(clone: Path, ref: str) -> Optional[str]:
    """Return the commit *ref* names in the push clone, or None."""
    proc = _git(clone, "rev-parse", "--quiet", "--verify", f"{ref}^{{commit}}", check=False, quiet=True)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def check_folder(folder: os.PathLike | str) -> str:
    """Return the real path of *folder* after checking it holds a repository.

    Only looks at the file system: no git command is run there.
    """
    key = C.folder_key(folder)
    if not os.path.lexists(os.path.join(key, ".git")):
        raise PushError(f"{key} is not the top folder of a git repository (it has no .git)")
    check_repository(key)
    root = str(push_root())
    if _within(root, key) or _within(os.path.realpath(root), key):
        raise PushError(f"the push clones in {root} would be inside {key}, where a box can write; "
                        "set WALLS_HOME to a folder outside it")
    return key


def check_repository(key: str) -> None:
    """Refuse a walled repository whose ``.git`` leads out of the walled folder.

    A box writes ``.git``.  git, fetching from it, would follow a ``.git``
    that is a file or a link, a ``commondir``, the alternates lists, a
    ``refStorage`` with an address, and links in place of ``objects`` or
    ``refs`` or of anything in them to wherever they point: to another
    repository of the user's, whose commits would then be offered for
    pushing.  So ``.git`` must be a real folder with its parts inside the
    walled folder.  A box that runs meanwhile could still change ``.git``
    between this and the fetch.  A linked worktree (``.git`` is a file) is refused; push
    from the repository it belongs to.

    Raises
    ------
    PushError
    """
    git_dir = os.path.join(key, ".git")
    if os.path.islink(git_dir) or not os.path.isdir(git_dir):
        kind = "a link" if os.path.islink(git_dir) else "a file (a linked worktree or a submodule)"
        raise PushError(f"{git_dir} is {kind}, not a folder. walls push works on a repository whose .git is "
                        "a folder of its own; push from the repository this one belongs to. For a submodule, "
                        "run in the top folder of that repository: walls push --setup URL --submodule PATH")

    _check_git_dir(git_dir, key)


def _check_git_dir(git_dir: str, key: str) -> None:
    """Refuse a git folder with a part that leads out of the walled folder *key*.

    Raises
    ------
    PushError
    """
    def inside(path: str) -> bool:
        return _within(os.path.realpath(path), key)

    for name in ("objects", "refs", "packed-refs", "HEAD", "config", "objects/info", "objects/pack"):
        path = os.path.join(git_dir, name)
        if os.path.lexists(path) and not inside(path):
            raise PushError(f"{path} leads out of the walled folder (to {printable(os.path.realpath(path))}); "
                            "walls push does not follow it")
    if os.path.lexists(os.path.join(git_dir, "commondir")):
        raise PushError(f"{git_dir} has a 'commondir' file: it takes its objects and branches from another "
                        "repository. walls push does not follow it.")
    _check_ref_storage(os.path.join(git_dir, "config"))
    for name in ("refs", "reftable"):
        _refuse_links(os.path.join(git_dir, name), key)
    _check_objects(os.path.join(git_dir, "objects"), key, set())


#: The setting that says how branches are kept.  Git reads it from ``.git/config`` itself only, not from a
#: file that one includes; a newer git takes an address in it, of a folder anywhere.
_REF_STORAGE = re.compile(r"refstorage\s*=", re.IGNORECASE)
_REF_STORAGE_PLAIN = re.compile(r"refstorage[ \t]*=[ \t]*(\"?)(files|reftable)\1[ \t]*(?:[#;][^\n]*)?\r?(?:\n|\Z)",
                                re.IGNORECASE)


def _check_ref_storage(config: str) -> None:
    """Refuse a git *config* file whose ``extensions.refStorage`` is more than the name of a format."""
    try:
        with open(config, encoding="utf-8", errors="surrogateescape", newline="") as fh:
            text = fh.read()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise PushError(f"{config} cannot be read ({exc.strerror})") from exc
    for found in _REF_STORAGE.finditer(text):
        if not _REF_STORAGE_PLAIN.match(text, found.start()):
            raise PushError(f"{config} has a refStorage that is not just 'files' or 'reftable': it can name a "
                            "folder of another repository. walls push does not follow it.")


def _refuse_links(folder: str, key: str) -> None:
    """Refuse links anywhere in *folder*, a part of a git folder in the walled folder *key*.

    Git makes none there.  *folder* itself may be a link that stays inside *key*.
    """
    if not os.path.lexists(folder):
        return
    if not _within(os.path.realpath(folder), key):
        raise PushError(f"{folder} leads out of the walled folder (to {printable(os.path.realpath(folder))}); "
                        "walls push does not follow it")
    todo = [os.path.realpath(folder)]
    while todo:
        here = todo.pop()
        try:
            with os.scandir(here) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        raise PushError(f"{printable(entry.path)} is a link. Git makes no links there, and this one "
                                        "could lead to another repository; walls push does not follow it")
                    if entry.is_dir(follow_symlinks=False):
                        todo.append(entry.path)
        except NotADirectoryError:
            continue
        except OSError as exc:
            raise PushError(f"{printable(here)} cannot be read ({exc.strerror})") from exc


def _check_objects(objects: str, key: str, seen: set) -> None:
    """Refuse a folder of git objects that takes some from outside the walled folder *key*.

    An ``alternates`` file names other such folders, and git follows theirs
    in turn: each is looked at like the first.  *seen* holds the folders
    that were.
    """
    real = os.path.realpath(objects)
    if real in seen:
        return
    seen.add(real)
    if len(seen) > MAX_ALTERNATES:
        raise PushError(f"{objects} is one of more than {MAX_ALTERNATES} folders of objects that name each other; "
                        "walls push does not follow them")
    _refuse_links(objects, key)
    alternates = os.path.join(objects, "info", "alternates")
    if os.path.lexists(alternates):
        try:
            with open(alternates, encoding="utf-8", errors="surrogateescape", newline="") as fh:
                lines = [line for line in fh.read().split("\n") if line]      # as git splits it, nothing stripped
        except OSError as exc:
            raise PushError(f"{alternates} cannot be read ({exc.strerror})") from exc
        for line in lines:
            target = line if os.path.isabs(line) else os.path.join(objects, line)
            if line.startswith(("#", '"')) or "\0" in line or not _within(os.path.realpath(target), key):
                raise PushError(f"{alternates} names objects outside the walled folder "
                                f"({printable(line[:200])}); walls push does not use them. Run 'git repack -a -d' "
                                "in the repository and remove the file.")
            _check_objects(target, key, seen)


def check_submodule_path(path: str) -> str:
    """Return *path*, the place of a submodule in the walled repository, as git writes it.

    Raises
    ------
    PushError
        For a path that is empty, absolute, leads upwards, names a ``.git`` or
        holds characters that cannot be printed.
    """
    norm = os.path.normpath(path.strip()) if path.strip() else ""
    parts = norm.split("/") if norm else []
    if (not parts or os.path.isabs(norm) or any(p in ("", ".", "..") or p.lower() == ".git" for p in parts)
            or any(not c.isprintable() for c in norm)):
        raise PushError(f"not the path of a submodule in the walled repository: {printable(path)!r}")
    return norm


def submodule_git_dir(key: str, path: str) -> str:
    """Return the git folder of the submodule at *path* of the walled repository *key*.

    Read from the file system, without git and without ``.gitmodules``: a
    box writes all of it.  The submodule's ``.git`` is a folder, or a file
    that names one (git keeps it under ``.git/modules`` of the repository);
    either way it must lie inside the walled folder with all its parts, as
    the repository's own ``.git`` must (`check_repository`).

    Raises
    ------
    PushError
    """
    shown = printable(path)
    work = os.path.join(key, path)
    if not _within(os.path.realpath(work), key):
        raise PushError(f"submodule {shown} leads out of the walled folder; walls push does not follow it")
    dot = os.path.join(work, ".git")
    if os.path.islink(dot):
        raise PushError(f"{printable(dot)} is a link; walls push does not follow it")
    if os.path.isdir(dot):
        git_dir = dot
    elif os.path.isfile(dot):
        try:
            with open(dot, encoding="utf-8", errors="surrogateescape") as fh:
                text = fh.read(GITFILE_READ)
        except OSError as exc:
            raise PushError(f"{printable(dot)} cannot be read ({exc.strerror})") from exc
        named = re.fullmatch(r"gitdir: ([^\n]+)\n?", text)
        if not named:
            raise PushError(f"{printable(dot)} does not name a git folder")
        target = named.group(1)
        git_dir = os.path.realpath(target if os.path.isabs(target) else os.path.join(work, target))
        if not _within(git_dir, key):
            raise PushError(f"submodule {shown} keeps its commits outside the walled folder "
                            f"(in {printable(git_dir)}); walls push does not follow it")
        if not os.path.isdir(git_dir):
            raise PushError(f"submodule {shown} names a git folder that is not there ({printable(git_dir)})")
    else:
        raise PushError(f"submodule {shown} is not checked out in {key} (it has no .git); "
                        "its commits cannot be read")
    _check_git_dir(git_dir, key)
    return git_dir


def runs_commands(key: str) -> List[str]:
    """What in the walled repository makes git run programs: hooks and some settings.

    Read from the files, without git.  For `walls check`: these run when
    *you* use git in the folder, not when walls does.  The answer holds
    until a box next writes there.
    """
    git_dir = os.path.join(key, ".git")
    found: List[str] = []
    try:
        hooks = sorted(n for n in os.listdir(os.path.join(git_dir, "hooks")) if not n.endswith(".sample"))
    except OSError:
        hooks = []
    if hooks:
        found.append("hooks: " + ", ".join(printable(h)[:40] for h in hooks[:10])
                     + (f" and {len(hooks) - 10} more" if len(hooks) > 10 else ""))
    try:
        with open(os.path.join(git_dir, "config"), encoding="utf-8", errors="replace") as fh:
            text = fh.read(1 << 20)
    except OSError:
        text = ""
    section = ""
    keys = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"\[\s*([A-Za-z0-9.-]+)", line)
        if m:
            section = m.group(1).lower()
            if section in ("include", "includeif"):
                keys.append(section)
            continue
        name = line.split("=", 1)[0].strip().lower()
        if not name or line.startswith(("#", ";")):
            continue
        full = f"{section}.{name}"
        if (full in _COMMAND_KEYS or section in ("filter", "alias", "credential", "diff", "merge", "url")
                or name in ("sshcommand", "hookspath", "fsmonitor", "editor", "pager", "askpass")):
            keys.append(full)
    if keys:
        shown = list(dict.fromkeys(keys))
        found.append("settings: " + ", ".join(printable(k)[:60] for k in shown[:12])
                     + (f" and {len(shown) - 12} more" if len(shown) > 12 else ""))
    return found


_COMMAND_KEYS = frozenset({"core.hookspath", "core.sshcommand", "core.fsmonitor", "core.editor", "core.pager",
                           "core.askpass", "core.gitproxy", "gpg.program", "sequence.editor",
                           "uploadpack.packobjectshook", "protocol.ext.allow"})


def check_url(url: str, folder: str) -> None:
    """Refuse a remote that git would misread or that a box can write."""
    if not url or url.startswith("-") or any(not c.isprintable() for c in url):
        raise PushError(f"not a usable remote: {printable(url)!r}")
    local = url[7:] if url.startswith("file://") else url
    if os.path.exists(local) and _within(os.path.realpath(local), folder):
        raise PushError("the remote is inside the walled folder, where a box can write")


def check_branch(clone: Path, branch: str) -> None:
    """Refuse a branch name that is not a plain branch name."""
    _check_name(clone, branch, "heads", "branch")


def _check_name(clone: Path, name: str, kind: str, called: str) -> None:
    """Refuse a *name* that is no plain name of a ref in ``refs/KIND``."""
    bad = (not name or name.startswith("-") or name == "HEAD"
           or any(c in name for c in ":*?[\\^~ \t\n") or ".." in name or "@{" in name)
    if bad or _git(clone, "check-ref-format", f"refs/{kind}/{name}", check=False, quiet=True).returncode != 0:
        raise PushError(f"not a {called} name: {printable(name)!r}")


def is_set_up(folder: os.PathLike | str) -> bool:
    """True if the repository in *folder* has a push clone."""
    return (clone_path(folder) / "HEAD").exists()


def remote_url(clone: Path) -> str:
    """Return the remote the push clone pushes to."""
    proc = _git(clone, "config", "--get", "remote.origin.url", check=False, quiet=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise PushError(f"{clone} has no remote; remove it and run 'walls push --setup URL' again")
    return proc.stdout.strip()


def setup(folder: os.PathLike | str, url: str, change: bool = False) -> Path:
    """Make the push clone for the repository in *folder*, pushing to *url*.

    The remote comes from the user and is kept in the push clone. It is never
    read from the walled repository, where a box could have changed it to
    another repository the user may write to.

    Args:
        folder: The walled folder, the top of its repository.
        url: The repository to push to.
        change: If the folder has a push clone for another address, point it
            at *url* instead of refusing.

    Returns:
        The path of the push clone.

    Raises:
        OtherRemote: If the push clone pushes elsewhere and *change* is not set.
    """
    key = check_folder(folder)
    check_url(url, key)
    clone = clone_path(key)
    if clone.exists():
        _use_clone(clone, url, change)
    else:
        _make_clone(clone, url, key)
    return clone


def _use_clone(clone: Path, url: str, change: bool) -> None:
    """Bring the push clone *clone*, which is there already, up to date for the address *url*.

    With another address than it has: refused (`OtherRemote`) unless
    *change*.  A changed clone forgets what it knew of the old remote, so
    that the next push is compared with the new one alone.
    """
    if not (clone / "HEAD").exists():
        raise PushError(f"{clone} exists and is not a push clone; remove that folder to set up again")
    current = remote_url(clone)
    if current != url:
        if not change:
            raise OtherRemote(clone, current, url)
        _git(clone, "remote", "remove", "origin")
        _git(clone, "remote", "add", "origin", url)
    fetch_remote(clone)
    if current != url:
        _git(clone, "remote", "set-head", "origin", "--auto", check=False, quiet=True)


def _make_clone(clone: Path, url: str, key: str) -> None:
    """Make the bare push clone *clone* for the walled folder *key*, pushing to *url*."""
    root = push_root()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    made = subprocess.run([_git_program(), "init", "--quiet", "--bare", str(clone)], cwd=str(root),
                          env=_git_env())
    if made.returncode != 0:
        raise PushError(f"could not make {clone}")
    _git(clone, "remote", "add", "origin", url)
    _git(clone, "config", "walls.source", key)
    fetch_remote(clone)
    _git(clone, "remote", "set-head", "origin", "--auto", check=False, quiet=True)


def _setting(clone: Path, name: str, every: bool = False) -> List[str]:
    """The values of the setting *name* in the push clone (the first only, unless *every*)."""
    proc = _git(clone, "config", "--get-all" if every else "--get", name, check=False, quiet=True)
    return [line for line in proc.stdout.splitlines() if line] if proc.returncode == 0 else []


def submodule_is_set_up(folder: os.PathLike | str, path: str) -> bool:
    """True if the submodule at *path* of the repository in *folder* has a push clone."""
    return (submodule_clone_path(folder, path) / "HEAD").exists()


def setup_submodule(folder: os.PathLike | str, path: str, url: str, branch: Optional[str] = None,
                    change: bool = False) -> Path:
    """Make the push clone for the submodule at *path* of the repository in *folder*.

    The address comes from the user, as for the repository itself.  The one
    in ``.gitmodules`` is never read: a box writes that file, and could name
    another repository the user may write to.

    Args:
        folder: The walled folder, the top of the repository that has the submodule.
        path: Where the submodule is, from the top of that repository.
        url: The repository the submodule's commits are pushed to.
        branch: The branch there that is moved to the submodule's commit;
            None for the default branch of that repository.
        change: If the submodule has a push clone for another address, point
            it at *url* instead of refusing (`OtherRemote`).

    Returns:
        The path of the push clone.
    """
    key = check_folder(folder)
    path = check_submodule_path(path)
    if not is_set_up(key):
        raise PushError("no push clone for this folder yet; run 'walls push --setup URL' for the repository "
                        "itself first, then for its submodule")
    submodule_git_dir(key, path)
    check_url(url, key)
    clone = submodule_clone_path(key, path)
    if branch is not None:
        check_branch(clone_path(key), branch)
    if clone.exists():
        _use_clone(clone, url, change)
    else:
        _make_clone(clone, url, key)
        _git(clone, "config", "walls.submodule", path)
    if branch is not None:
        _git(clone, "config", "walls.branch", branch)
    main = clone_path(key)
    if path not in _setting(main, "walls.submodule", every=True):
        _git(main, "config", "--add", "walls.submodule", path)
    return clone


def submodule_branch(clone: Path) -> str:
    """The branch a submodule's commit is pushed to: the one chosen at setup, else the remote's default.

    Raises
    ------
    PushError
        If none was chosen and the remote has no default branch (it is empty).
    """
    chosen = _setting(clone, "walls.branch")
    if chosen:
        return chosen[0]
    for attempt in (0, 1):
        proc = _git(clone, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", check=False, quiet=True)
        name = proc.stdout.strip()
        if proc.returncode == 0 and name.startswith("origin/"):
            return name[len("origin/"):]
        if attempt == 0:
            _git(clone, "remote", "set-head", "origin", "--auto", check=False, quiet=True)
    raise PushError(f"{printable(remote_url(clone))} has no default branch to push the submodule's commits to; "
                    "name one: walls push --setup URL --submodule PATH --submodule-branch BRANCH")


def submodules(folder: os.PathLike | str) -> List[Dict[str, str]]:
    """The submodules of the repository in *folder* that have a push clone: path, clone, url, branch."""
    key = check_folder(folder)
    if not is_set_up(key):
        return []
    found = []
    for path in dict.fromkeys(_setting(clone_path(key), "walls.submodule", every=True)):
        if not submodule_is_set_up(key, path):
            continue
        clone = submodule_clone_path(key, path)
        found.append({"path": path, "clone": str(clone), "url": remote_url(clone),
                      "branch": (_setting(clone, "walls.branch") or [""])[0]})
    return found


#: What git or the host says when the repository asked for is not there (or may not be seen).
_NOT_THERE = ("repository not found", "does not appear to be a git repository", "not found", "does not exist",
              "could not be found")
_GITHUB = re.compile(r"(?:https://|ssh://git@|git@)github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?\Z")


def not_there_hint(url: str, said: str) -> str:
    """What to do when the fetch from *url* failed because the repository is not there; empty for another failure.

    *said* is what git printed.  For a repository on GitHub the command of
    GitHub's own client that creates it is named.
    """
    if not any(words in said.lower() for words in _NOT_THERE):
        return ""
    empty = ("It has to be empty: a repository made with a README, a licence or a .gitignore has a commit "
             "that your branch does not build on.")
    at_github = _GITHUB.match(url)
    if not at_github:
        return ("\nIf the repository does not exist yet, create it on the host first, empty, and run this again. "
                + empty)
    name = f"{at_github.group(1)}/{at_github.group(2)}"
    return ("\nIf the repository does not exist yet, create it first, outside the box, and run this again:\n"
            f"    gh repo create {name} --private      (or --public)\n"
            "Leave out --add-readme, --license and --gitignore. " + empty + "\n"
            "If it does exist, GitHub says the same when your key or login has no access to it.")


def fetch_remote(clone: Path) -> None:
    """Bring the push clone's view of the remote up to date.

    Raises
    ------
    PushError
        If the remote cannot be fetched from; with git's own words, and
        with what to do when the repository is not there.
    """
    proc = _git(clone, "fetch", "--quiet", "--prune", "--no-tags", "origin", check=False, quiet=True)
    if proc.returncode != 0:
        url = remote_url(clone)
        said = printable(" ".join((proc.stderr or "").split()))
        raise PushError(f"could not fetch from {printable(url)}"
                        + (f"; git said: {said[:REASON_SHOWN]}" if said else "") + not_there_hint(url, said))


def _fetch_ref(clone: Path, folder: str, ref: str, to: str, called: str) -> None:
    """Copy *ref* of the walled repository to the ref *to* of the push clone, every object checked."""
    proc = _git(clone, "-c", "protocol.file.allow=always", "-c", "fetch.fsckObjects=true",
                "fetch", "--quiet", "--no-tags",
                "--no-recurse-submodules", "--no-write-fetch-head", "file://" + folder,
                f"+{ref}:{to}", check=False, quiet=True)
    if proc.returncode != 0:
        said = printable(" ".join((proc.stderr or "").split()))[:REASON_SHOWN]
        raise PushError(f"could not fetch {called} from {folder}"
                        + (f"; git said: {said}" if said else f" (is there such a {called.split()[0]}?)"))


def fetch_branch(clone: Path, folder: str, branch: str) -> str:
    """Copy *branch* from the walled repository into the push clone.

    Every object that arrives is checked (``fetch.fsckObjects``): the walled
    repository is written by a box, and a malformed object is not passed on to
    the remote.

    Returns:
        The commit the branch is at.
    """
    check_branch(clone, branch)
    _fetch_ref(clone, folder, f"refs/heads/{branch}", FETCHED + branch, f"branch {branch}")
    tip = _resolve(clone, FETCHED + branch)
    if tip is None:
        raise PushError(f"branch {branch} did not arrive from {folder}")
    return tip


def fetch_submodule(clone: Path, git_dir: str, commit: str) -> None:
    """Copy *commit* from a submodule's git folder in the walled folder into its push clone.

    The commit is asked for by its id, which comes from the repository's own
    branch as walls fetched it, not from anything in the submodule.  Should
    the submodule's git folder not hand out a commit by id, its branches are
    fetched instead.  Every object is checked, as for a branch (`fetch_branch`).

    Raises
    ------
    PushError
        If the commit did not arrive.
    """
    fetch = ("-c", "protocol.file.allow=always", "-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags",
             "--no-recurse-submodules", "--no-write-fetch-head", "file://" + git_dir)
    proc = _git(clone, *fetch, f"+{commit}:{FETCHED_SUBMODULE}", check=False, quiet=True)
    if proc.returncode != 0:
        again = _git(clone, *fetch, "+refs/heads/*:refs/walled-submodule/heads/*", check=False, quiet=True)
        proc = again if again.returncode != 0 else proc
    if _resolve(clone, commit) is None:
        said = printable(" ".join((proc.stderr or "").split()))[:REASON_SHOWN]
        raise PushError(f"the commit {commit[:12]} did not arrive from {printable(git_dir)}"
                        + (f"; git said: {said}" if said else ""))


def gitlinks(clone: Path, tip: str) -> Dict[str, str]:
    """The submodules that the commit *tip* records: path to the commit each is at."""
    found: Dict[str, str] = {}
    for entry in _git(clone, "ls-tree", "-r", "-z", tip, quiet=True).stdout.split("\0"):
        meta, tab, path = entry.partition("\t")
        fields = meta.split()
        if tab and len(fields) == 3 and fields[0] == "160000" and re.fullmatch(r"[0-9a-f]{40,64}", fields[2]):
            found[path] = fields[2]
    return found


def sensitive(paths: Sequence[str]) -> List[str]:
    """Return those of *paths* that something acts on by itself (see SENSITIVE_PARTS).

    Names are compared without regard to case: some file systems, and so some
    of the tools that read these files, do not tell ``.GitHub`` from ``.github``.
    """
    return [p for p in paths if any(part.lower() in SENSITIVE_PARTS for part in p.split("/"))]


def _names(clone: Path, *args: str) -> List[str]:
    """Run a git command that prints file names separated by NUL, and return them."""
    return [n for n in _git(clone, *args, quiet=True).stdout.split("\0") if n.strip("\n")]


def _empty_tree(clone: Path) -> str:
    """Return the id of the tree without files."""
    return _git(clone, "hash-object", "-t", "tree", "/dev/null", quiet=True).stdout.strip()


def _changed_files(clone: Path, tip: str, remote_tip: Optional[str]) -> List[str]:
    """Every file that a push of *tip* changes on the remote, from every side.

    The history comes from a box, so no single commit is trusted as "the one
    to compare with" (a commit date, for one, is whatever the box wrote). The
    result is the union of

    - the difference between *tip* and every commit the remote already has
      that the new commits start from (the empty tree when there is none),
    - the files of every new commit against each of its parents, merges
      included, and a first commit against the empty tree,
    - the difference from the remote branch when it exists, else from the
      commit shared with the remote's default branch.
    """
    found: set = set()
    listed = _git(clone, "rev-list", "--boundary", tip, "--not", "--remotes=origin", quiet=True).stdout.split()
    bases = [line[1:] for line in listed if line.startswith("-")]
    if not bases and listed:  # new commits that start from nothing the remote has
        bases = [_empty_tree(clone)]
    if remote_tip:
        bases.append(remote_tip)
    else:
        head = _resolve(clone, "refs/remotes/origin/HEAD")
        shared = _git(clone, "merge-base", tip, head, check=False, quiet=True).stdout.strip() if head else ""
        if shared:
            bases.append(shared)
    for base in dict.fromkeys(bases):
        found.update(_names(clone, "diff", "--name-only", "-z", "--no-renames", base, tip))
    found.update(_names(clone, "log", "-m", "--root", "--name-only", "-z", "--no-renames", "--format=",
                        tip, "--not", "--remotes=origin"))
    return sorted(found)


def _set_up(folder: os.PathLike | str) -> Tuple[str, Path]:
    """The key of *folder* and its push clone; a `PushError` when there is none."""
    key = check_folder(folder)
    if not is_set_up(key):
        raise PushError("no push clone for this folder yet; run 'walls push --setup URL' "
                        "with the address of the repository to push to")
    return key, clone_path(key)


def review(folder: os.PathLike | str, branch: str, expect: Optional[str] = None) -> Review:
    """Fetch *branch* from the walled repository and describe what a push would send.

    Args:
        folder: The walled folder, the top of its repository.
        branch: The branch to push.
        expect: A commit hash or its start; the push is refused if the branch
            is not at that commit.

    Raises:
        PushError: If there is no push clone, the branch cannot be fetched, it
            is not at the expected commit, or the remote branch has commits
            the walled one lacks.
    """
    key, clone = _set_up(folder)
    url = remote_url(clone)
    if expect is not None and not re.fullmatch(rf"[0-9a-fA-F]{{{MIN_EXPECT},64}}", expect):
        raise PushError(f"the expected commit must be at least {MIN_EXPECT} characters of its hash")
    fetch_remote(clone)
    tip = fetch_branch(clone, key, branch)
    if expect is not None and not tip.startswith(expect.lower()):
        raise PushError(f"{branch} is at {tip[:12]}, not at {expect} as expected; nothing pushed")
    result = _describe(clone, branch, tip, url)
    moved = set(result.files)
    for path, commit in sorted(gitlinks(clone, tip).items()):
        try:
            known = check_submodule_path(path) == path and submodule_is_set_up(key, path)
        except PushError:
            known = False
        if known:
            sub = review_submodule(key, path, commit)
            if sub is not None:
                result.submodules.append(sub)
        elif path in moved:
            result.left_out.append((path, commit))
    return result


def _describe(clone: Path, branch: str, tip: str, url: str, path: str = "") -> Review:
    """Describe what pushing the commit *tip* to *branch* of the push clone's remote would send.

    *path* names the submodule, when the push clone is one of a submodule.

    Raises
    ------
    PushError
        If the remote branch has commits that *tip* does not build on.
    """
    remote_tip = _resolve(clone, f"refs/remotes/origin/{branch}")
    if remote_tip and remote_tip != tip:
        ancestor = _git(clone, "merge-base", "--is-ancestor", remote_tip, tip, check=False, quiet=True)
        if ancestor.returncode != 0 and path:
            raise PushError(f"submodule {printable(path)}: {branch} on its remote ({remote_tip[:12]}) has commits "
                            f"that the submodule's commit ({tip[:12]}) does not build on. In the box, merge that "
                            "branch in the submodule and commit the submodule's new commit in the repository; "
                            "nothing pushed")
        if ancestor.returncode != 0:
            raise PushError(f"{branch} on the remote ({remote_tip[:12]}) has commits that the walled "
                            "branch does not build on: its history was rewritten, or somebody else "
                            "pushed. Merge the remote branch in the box first; nothing pushed")
    result = Review(branch=branch, tip=tip, url=url, remote_tip=remote_tip, path=path, clone=clone)
    if result.up_to_date:
        return result
    log = _git(clone, "log", "-z", "--format=%h%x1f%s%x1f%an%x1f%ad", "--date=short", tip,
               "--not", "--remotes=origin", quiet=True).stdout
    for entry in filter(None, log.split("\0")):
        parts = (entry.strip("\n").split("\x1f") + ["", "", ""])[:4]
        result.commits.append(Commit(*(printable(p) for p in parts)))
    result.files = _changed_files(clone, tip, remote_tip)
    if remote_tip:
        result.sensitive = sensitive(result.files)
    else:
        # A branch that is new on the remote: a file that acts by itself counts
        # even when no new commit touches it. A workflow file that came with
        # another remote branch runs for this branch's name too.
        result.sensitive = sensitive(_names(clone, "ls-tree", "-r", "--name-only", "-z", tip))
    result.stat = f"{len(result.files)} file(s) changed"
    return result


def review_submodule(key: str, path: str, commit: str) -> Optional[Review]:
    """Describe what it takes to bring the remote of the submodule at *path* to hold *commit*.

    *commit* is what the fetched branch of the repository records for the
    submodule.  If some branch of the submodule's remote has it already,
    nothing is read from the walled folder and None is returned.  Otherwise
    the commit is copied from the submodule's git folder there, and the push
    moves one branch of the remote forward to it (`submodule_branch`).

    Raises
    ------
    PushError
        If the commit cannot be had, or that branch has commits it does not build on.
    """
    clone = submodule_clone_path(key, path)
    fetch_remote(clone)
    if _resolve(clone, commit) and not _git(clone, "rev-list", "-n", "1", commit, "--not", "--remotes=origin",
                                            quiet=True).stdout.strip():
        return None
    fetch_submodule(clone, submodule_git_dir(key, path), commit)
    return _describe(clone, submodule_branch(clone), commit, remote_url(clone), path=path)


def _commit(clone: Path, commit: str) -> Commit:
    """One commit of the push clone, as it is shown."""
    said = _git(clone, "log", "-1", "--format=%h%x1f%s%x1f%an%x1f%ad", "--date=short", commit, quiet=True).stdout
    return Commit(*(printable(p) for p in (said.strip("\n").split("\x1f") + ["", "", ""])[:4]))


def _remote_tag(clone: Path, name: str) -> Optional[str]:
    """What the tag *name* is on the remote now, or None when there is none."""
    ref = f"refs/tags/{name}"
    proc = _git(clone, "ls-remote", "--quiet", "origin", ref, check=False, quiet=True)
    if proc.returncode != 0:
        said = printable(" ".join((proc.stderr or "").split()))[:REASON_SHOWN]
        raise PushError(f"could not ask {printable(remote_url(clone))} for its tags" + (f"; git said: {said}" if said else ""))
    for line in proc.stdout.splitlines():
        found, _, called = line.partition("\t")
        if called == ref:
            return found
    return None


def review_tag(folder: os.PathLike | str, name: str, branch: Optional[Review] = None) -> Tag:
    """Fetch the tag *name* from the walled repository and describe it.

    A tag brings no commits of its own to the remote: they would go there
    without having been listed.  Its commit has to be on a branch of the
    remote, or in the branch that is pushed before it.

    Parameters
    ----------
    folder
        The walled folder, the top of its repository.
    name
        The tag.
    branch
        What `review` said of the branch that is pushed before the tag, if one is.

    Raises
    ------
    PushError
        If the tag cannot be fetched, does not name a commit, is another one
        on the remote already, or its commit would not be on the remote.
    """
    key, clone = _set_up(folder)
    _check_name(clone, name, "tags", "tag")
    if branch is None:
        fetch_remote(clone)
    _fetch_ref(clone, key, f"refs/tags/{name}", FETCHED_TAG, f"tag {name}")
    found = _git(clone, "rev-parse", "--verify", "--quiet", FETCHED_TAG, quiet=True).stdout.strip()
    kind = _git(clone, "cat-file", "-t", found, quiet=True).stdout.strip()
    commit, tagger, message = found, "", []
    if kind == "tag":
        head, _, text = _git(clone, "cat-file", "tag", found, quiet=True).stdout.partition("\n\n")
        fields = dict(line.partition(" ")[::2] for line in reversed(head.splitlines()))
        commit, kind = fields.get("object", ""), fields.get("type", "")
        if fields.get("tag") != name:
            raise PushError(f"tag {name} calls itself {printable(fields.get('tag', ''))!r}; nothing pushed")
        tagger = printable(re.sub(r" \d+ [+-]\d+$", "", fields.get("tagger", "")))
        message = [printable(line) for line in text.strip("\n").split("\n")]
    if kind != "commit":
        raise PushError(f"tag {name} does not name a commit; nothing pushed")
    there = _remote_tag(clone, name)
    if there is not None and there != found:
        raise PushError(f"the remote has another tag {name} already. walls does not move a tag: give the new one "
                        "another name; nothing pushed")
    pushed = [branch.tip] if branch is not None else []
    if there is None and _git(clone, "rev-list", "-n", "1", commit, "--not", "--remotes=origin", *pushed,
                              quiet=True).stdout.strip():
        raise PushError(f"tag {name} is at {commit[:12]}, which no branch on the remote has"
                        + (f", nor {branch.branch}" if branch is not None else "")
                        + f". Push it with its branch: walls push BRANCH --tag {name}; nothing pushed")
    automation = [f for f in _names(clone, "ls-tree", "-r", "--name-only", "-z", commit)
                  if f.startswith(".github/workflows/") or f == ".gitlab-ci.yml"]
    return Tag(name=name, object=found, commit=_commit(clone, commit), url=remote_url(clone), on_remote=there is not None,
               tagger=tagger, message=message, automation=automation)


def push_tag(folder: os.PathLike | str, tag: Tag) -> None:
    """Push exactly the tag that *tag* described. Git refuses it when the remote got one of that name meanwhile."""
    if _git(clone_path(folder), "push", "origin", f"{tag.object}:refs/tags/{tag.name}", check=False).returncode != 0:
        raise PushError(f"git push of tag {tag.name} failed; the tag is not on the remote")


def push(folder: os.PathLike | str, what: Review) -> None:
    """Push exactly the commits that *what* described: each submodule's first, then the branch.

    The branch names the submodules' commits, so it is pushed only when all
    of those have arrived.
    """
    for sub in what.submodules:
        assert sub.clone is not None
        proc = _git(sub.clone, "push", "origin", f"{sub.tip}:refs/heads/{sub.branch}", check=False)
        if proc.returncode != 0:
            raise PushError(f"git push of submodule {printable(sub.path)} failed; {what.branch} was not pushed")
    if what.up_to_date:
        return
    clone = clone_path(folder)
    proc = _git(clone, "push", "origin", f"{what.tip}:refs/heads/{what.branch}", check=False)
    if proc.returncode != 0:
        raise PushError("git push failed; the branch was not changed on the remote"
                        + ("" if not what.submodules else " (the submodules' commits were pushed)"))


def status(folder: os.PathLike | str) -> Dict[str, str]:
    """Return where the push clone of *folder* is and where it pushes to."""
    key = check_folder(folder)
    clone = clone_path(key)
    if not is_set_up(key):
        return {}
    return {"clone": str(clone), "url": remote_url(clone)}


# --------------------------------------------------------------------------
# The other way: what the remote has, handed to the walled folder
# --------------------------------------------------------------------------

#: The file `fetch` writes into the top of the walled folder.
BUNDLE = "walls-fetch.bundle"


@dataclass
class Fetched:
    """What `fetch` found and wrote."""

    branch: str
    url: str
    #: The commit the remote's branch is at.
    remote_tip: str
    #: The commit the folder's branch of that name is at, or None when it has none.
    have: Optional[str]
    #: How many commits of the remote's branch the folder's branch lacks.
    commits: int
    #: The bundle in the walled folder, or None when the folder lacks nothing.
    path: Optional[Path]
    #: With all branches: the names of those the bundle holds. Empty for one branch.
    branches: List[str] = field(default_factory=list)


#: Where `fetch_all` keeps, in the push clone, what the branches of the walled folder are at.
FETCHED_ALL = "refs/walled-all/"


def _write_into(folder: str, name: str, source: Path) -> Path:
    """Copy the file *source* to *name* in the top of the walled *folder*, never through a link.

    A box can write the folder: where *name* is a link it made, the link is
    removed and a new file is made in its place, so nothing outside the
    folder is written.
    """
    top = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.unlink(name, dir_fd=top)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise PushError(f"{os.path.join(folder, name)} is in the way and cannot be removed: "
                            f"{exc.strerror or exc}") from None
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=top)
        with os.fdopen(fd, "wb") as out, open(source, "rb") as data:
            while True:
                block = data.read(1 << 20)
                if not block:
                    break
                out.write(block)
    finally:
        os.close(top)
    return Path(folder) / name


def fetch(folder: os.PathLike | str, branch: Optional[str] = None) -> Fetched:
    """Fetch what the remote has of *branch* and hand it to the walled folder as a bundle file.

    git is never run in the walled folder.  The push clone, which no box can
    write, fetches from the address it was set up with, using your own keys
    and login.  The commits the folder's branch lacks are written to the
    file `BUNDLE` in the top of the folder, for git in the box to fetch
    from: a box needs neither the network nor a login for it.

    Args:
        folder: The walled folder, the top of its repository.
        branch: The branch of the remote (default: its default branch).

    Raises:
        PushError: If the folder has no push clone, the remote cannot be
            fetched from or has no such branch, or the file cannot be written.
    """
    key = check_folder(folder)
    clone = clone_path(key)
    if not (clone / "HEAD").exists():
        raise PushError("no push clone for this folder yet; run 'walls push --setup URL' with the address of "
                        "the repository")
    fetch_remote(clone)
    if branch is None:
        _git(clone, "remote", "set-head", "origin", "--auto", check=False, quiet=True)
        proc = _git(clone, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", check=False, quiet=True)
        if proc.returncode != 0 or not proc.stdout.strip().startswith("origin/"):
            raise PushError("the remote has no default branch (is it empty?); name the branch: walls fetch BRANCH")
        branch = proc.stdout.strip()[len("origin/"):]
    check_branch(clone, branch)
    url = remote_url(clone)
    remote_tip = _resolve(clone, f"refs/remotes/origin/{branch}")
    if remote_tip is None:
        raise PushError(f"{printable(url)} has no branch {branch}")
    try:
        have: Optional[str] = fetch_branch(clone, key, branch)       # what the folder has: left out of the file
    except PushError:
        have = None
    if have and _git(clone, "merge-base", "--is-ancestor", remote_tip, have, check=False, quiet=True).returncode == 0:
        return Fetched(branch, url, remote_tip, have, 0, None)
    count = _git(clone, "rev-list", "--count", remote_tip, *([f"^{have}"] if have else []), quiet=True).stdout.strip()
    path = _bundle_into(clone, key, [f"refs/remotes/origin/{branch}", *([f"^{have}"] if have else [])])
    return Fetched(branch, url, remote_tip, have, int(count or 0), path)


def _bundle_into(clone: Path, key: str, what: Sequence[str]) -> Path:
    """Write a bundle of the revisions *what* of the push clone to `BUNDLE` in the walled folder *key*."""
    import tempfile

    fd, name = tempfile.mkstemp(dir=str(push_root()), suffix=".bundle")
    os.close(fd)
    try:
        _git(clone, "bundle", "create", "--quiet", name, *what, quiet=True)
        try:
            return _write_into(key, BUNDLE, Path(name))
        except OSError as exc:
            raise PushError(f"could not write {os.path.join(key, BUNDLE)}: {exc.strerror or exc}") from None
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def fetch_all(folder: os.PathLike | str) -> Fetched:
    """Fetch every branch of the remote and hand them to the walled folder as one bundle file.

    As `fetch`, for all branches at once: the bundle holds each branch of
    the remote that is at a commit the folder does not have (on a branch,
    or as origin/NAME from an earlier file), with the commits the folder
    lacks.  Tags are not brought along.

    Raises:
        PushError: As `fetch`.
    """
    key = check_folder(folder)
    clone = clone_path(key)
    if not (clone / "HEAD").exists():
        raise PushError("no push clone for this folder yet; run 'walls push --setup URL' with the address of "
                        "the repository")
    fetch_remote(clone)
    url = remote_url(clone)
    # what the folder has (its branches, and what an earlier file brought it as origin/NAME), checked as it
    # arrives and under names of its own: left out of the file
    proc = _git(clone, "-c", "protocol.file.allow=always", "-c", "fetch.fsckObjects=true", "fetch", "--quiet",
                "--no-tags", "--prune", "--no-recurse-submodules", "--no-write-fetch-head", "file://" + key,
                f"+refs/heads/*:{FETCHED_ALL}heads/*", f"+refs/remotes/origin/*:{FETCHED_ALL}origin/*",
                check=False, quiet=True)
    if proc.returncode != 0:
        said = printable(" ".join((proc.stderr or "").split()))[:REASON_SHOWN]
        raise PushError(f"could not read the branches of {key}" + (f"; git said: {said}" if said else ""))
    lacking = ["--exclude=refs/remotes/origin/HEAD", "--remotes=origin", "--not", f"--glob={FETCHED_ALL}"]
    tips = _git(clone, "for-each-ref", "--format=%(objectname) %(refname)", "refs/remotes/origin/",
                quiet=True).stdout.split("\n")
    have = set(_git(clone, "rev-list", f"--glob={FETCHED_ALL}", quiet=True).stdout.split()) \
        if _git(clone, "for-each-ref", "--count=1", FETCHED_ALL, quiet=True).stdout.strip() else set()
    branches = sorted(ref[len("refs/remotes/origin/"):] for tip, _, ref in (line.partition(" ") for line in tips)
                      if ref and ref != "refs/remotes/origin/HEAD" and tip not in have)
    if not branches:
        return Fetched("", url, "", None, 0, None)
    count = _git(clone, "rev-list", "--count", *lacking, quiet=True).stdout.strip()
    path = _bundle_into(clone, key, lacking)
    return Fetched("", url, "", None, int(count or 0), path, branches)
