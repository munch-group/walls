"""Push branches from a walled repository without running git in it.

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
from typing import Dict, List, Optional, Sequence

from . import config as C
from . import hostenv

#: Paths whose change is worth a second look before it reaches the remote:
#: they are run or obeyed by GitHub, by an editor, or by a tool on entering
#: the folder. Matched against every part of a changed path.
SENSITIVE_PARTS = (".github", ".gitlab-ci.yml", ".claude", ".vscode", ".idea", ".devcontainer",
                   ".envrc", ".gitmodules", ".gitattributes", ".pre-commit-config.yaml", ".mcp.json")

#: The shortest commit prefix accepted as "the commit I expect".
MIN_EXPECT = 7

#: How many changed files `walls push` prints before "and N more".
FILES_SHOWN = 50

#: How much of git's own words is shown when a fetch is refused.
REASON_SHOWN = 300

#: Where a fetched branch is kept in the push clone.
FETCHED = "refs/walled/"

_GIT_ENV_DROPPED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_COMMON_DIR",
                    "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_PARAMETERS", "GIT_EXEC_PATH", "GIT_EXTERNAL_DIFF")


class PushError(Exception):
    """Something that stops a push, with a message for the user."""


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

    @property
    def up_to_date(self) -> bool:
        """True if the remote branch is already at this commit."""
        return self.remote_tip == self.tip


def printable(text: str) -> str:
    """*text* with everything a terminal could act on replaced by ``?``.

    Commit messages, author names and file names come from the box.
    """
    return "".join(c if c.isprintable() else "?" for c in text)


def push_root() -> Path:
    """Return the folder that holds the push clones."""
    return C.walls_home() / "push"


def clone_path(folder: os.PathLike | str) -> Path:
    """Return where the push clone of the repository in *folder* is kept."""
    key = C.folder_key(folder)
    digest = hashlib.sha1(key.encode()).hexdigest()[:8]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(key)) or "repo"
    return push_root() / f"{name}-{digest}.git"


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
    """
    return {k: v for k, v in hostenv.build("git").items() if k not in _GIT_ENV_DROPPED}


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
    if not os.path.exists(os.path.join(key, ".git")):
        raise PushError(f"{key} is not the top folder of a git repository (it has no .git)")
    root = str(push_root())
    if _within(root, key) or _within(os.path.realpath(root), key):
        raise PushError(f"the push clones in {root} would be inside {key}, where a box can write; "
                        "set WALLS_HOME to a folder outside it")
    return key


def check_url(url: str, folder: str) -> None:
    """Refuse a remote that git would misread or that a box can write."""
    if not url or url.startswith("-") or any(not c.isprintable() for c in url):
        raise PushError(f"not a usable remote: {printable(url)!r}")
    local = url[7:] if url.startswith("file://") else url
    if os.path.exists(local) and _within(os.path.realpath(local), folder):
        raise PushError("the remote is inside the walled folder, where a box can write")


def check_branch(clone: Path, branch: str) -> None:
    """Refuse a branch name that is not a plain branch name."""
    bad = (not branch or branch.startswith("-") or branch == "HEAD"
           or any(c in branch for c in ":*?[\\^~ \t\n") or ".." in branch or "@{" in branch)
    if bad or _git(clone, "check-ref-format", f"refs/heads/{branch}", check=False, quiet=True).returncode != 0:
        raise PushError(f"not a branch name: {printable(branch)!r}")


def is_set_up(folder: os.PathLike | str) -> bool:
    """True if the repository in *folder* has a push clone."""
    return (clone_path(folder) / "HEAD").exists()


def remote_url(clone: Path) -> str:
    """Return the remote the push clone pushes to."""
    proc = _git(clone, "config", "--get", "remote.origin.url", check=False, quiet=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise PushError(f"{clone} has no remote; remove it and run 'walls push --setup URL' again")
    return proc.stdout.strip()


def setup(folder: os.PathLike | str, url: str) -> Path:
    """Make the push clone for the repository in *folder*, pushing to *url*.

    The remote comes from the user and is kept in the push clone. It is never
    read from the walled repository, where a box could have changed it to
    another repository the user may write to.

    Returns:
        The path of the push clone.
    """
    key = check_folder(folder)
    check_url(url, key)
    clone = clone_path(key)
    if clone.exists():
        if is_set_up(key) and remote_url(clone) == url:
            fetch_remote(clone)
            return clone
        raise PushError(f"{clone} exists already and pushes to {printable(remote_url(clone))}; "
                        "remove that folder to set up again")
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
    return clone


def fetch_remote(clone: Path) -> None:
    """Bring the push clone's view of the remote up to date."""
    try:
        _git(clone, "fetch", "--quiet", "--prune", "--no-tags", "origin")
    except PushError:
        raise PushError(f"could not fetch from {printable(remote_url(clone))}") from None


def fetch_branch(clone: Path, folder: str, branch: str) -> str:
    """Copy *branch* from the walled repository into the push clone.

    Every object that arrives is checked (``fetch.fsckObjects``): the walled
    repository is written by a box, and a malformed object is not passed on to
    the remote.

    Returns:
        The commit the branch is at.
    """
    check_branch(clone, branch)
    source = "file://" + folder
    proc = _git(clone, "-c", "protocol.file.allow=always", "-c", "fetch.fsckObjects=true",
                "fetch", "--quiet", "--no-tags",
                "--no-recurse-submodules", "--no-write-fetch-head", source,
                f"+refs/heads/{branch}:{FETCHED}{branch}", check=False, quiet=True)
    if proc.returncode != 0:
        said = printable(" ".join((proc.stderr or "").split()))[:REASON_SHOWN]
        raise PushError(f"could not fetch branch {branch} from {folder}"
                        + (f"; git said: {said}" if said else " (is there such a branch?)"))
    tip = _resolve(clone, FETCHED + branch)
    if tip is None:
        raise PushError(f"branch {branch} did not arrive from {folder}")
    return tip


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
    key = check_folder(folder)
    clone = clone_path(key)
    if not is_set_up(key):
        raise PushError("no push clone for this folder yet; run 'walls push --setup URL' "
                        "with the address of the repository to push to")
    url = remote_url(clone)
    if expect is not None and not re.fullmatch(rf"[0-9a-fA-F]{{{MIN_EXPECT},64}}", expect):
        raise PushError(f"the expected commit must be at least {MIN_EXPECT} characters of its hash")
    fetch_remote(clone)
    tip = fetch_branch(clone, key, branch)
    if expect is not None and not tip.startswith(expect.lower()):
        raise PushError(f"{branch} is at {tip[:12]}, not at {expect} as expected; nothing pushed")
    remote_tip = _resolve(clone, f"refs/remotes/origin/{branch}")
    if remote_tip and remote_tip != tip:
        ancestor = _git(clone, "merge-base", "--is-ancestor", remote_tip, tip, check=False, quiet=True)
        if ancestor.returncode != 0:
            raise PushError(f"{branch} on the remote ({remote_tip[:12]}) has commits that the walled "
                            "branch does not build on: its history was rewritten, or somebody else "
                            "pushed. Merge the remote branch in the box first; nothing pushed")
    result = Review(branch=branch, tip=tip, url=url, remote_tip=remote_tip)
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


def push(folder: os.PathLike | str, what: Review) -> None:
    """Push exactly the commit that *what* described to the remote branch."""
    clone = clone_path(folder)
    proc = _git(clone, "push", "origin", f"{what.tip}:refs/heads/{what.branch}", check=False)
    if proc.returncode != 0:
        raise PushError("git push failed; nothing was changed on the remote")


def status(folder: os.PathLike | str) -> Dict[str, str]:
    """Return where the push clone of *folder* is and where it pushes to."""
    key = check_folder(folder)
    clone = clone_path(key)
    if not is_set_up(key):
        return {}
    return {"clone": str(clone), "url": remote_url(clone)}
