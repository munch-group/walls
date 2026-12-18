#!/usr/bin/env python3
"""walls push with Git LFS, submodules, a linked worktree and a .git that is not a folder (plan step B8).

    python test/cluster/pushkinds.py DIR          # on any host; no box, no job

DIR is a fresh folder made by ``setup.sh``.  Everything is local: the
"remote" is a bare repository in DIR.  The script runs under a ``HOME`` and
``XDG_CONFIG_HOME`` of its own inside DIR, without ``SSH_AUTH_SOCK``, so
that no git configuration, credential helper, key or agent of the user is
used, and it checks that the installed walls did not change.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
real_home = os.path.expanduser("~")
home = os.path.join(directory, "home")
os.makedirs(os.path.join(home, ".config"), exist_ok=True)
ENV = {k: v for k, v in os.environ.items()
       if k not in ("SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "GIT_CONFIG_GLOBAL", "GNUPGHOME", "PYTHONUSERBASE",
                    "PIXI_HOME") and not k.startswith(("GIT_", "CONDA_"))}
ENV.update(HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"), XDG_RUNTIME_DIR=os.path.join(directory, "run"),
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.org", GIT_CONFIG_NOSYSTEM="1")
os.makedirs(ENV["XDG_RUNTIME_DIR"], exist_ok=True)
assert ENV["HOME"].startswith(directory) and "WALLS_HOME" not in ENV
results = []


def checksum() -> str:
    path = os.path.join(real_home, ".pixi", "bin", "walls")
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return "absent"


def git(cwd, *args, ok=True):
    r = subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "init.defaultBranch=main", *args], cwd=cwd,
                       env=ENV, capture_output=True, text=True)
    if ok and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {cwd}: {r.stderr}")
    return r.stdout.strip()


def walls(cwd, *args):
    r = subprocess.run([os.path.join(directory, "w"), *args], cwd=cwd, env=ENV, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=300)
    return r.returncode, (r.stdout + r.stderr).strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.replace("\n", "\n       ")[-700:])


def new_pair(name):
    remote = os.path.join(directory, f"{name}-remote.git")
    work = os.path.join(directory, f"{name}-proj")
    git(directory, "init", "--quiet", "--bare", remote)
    git(directory, "init", "--quiet", work)
    with open(os.path.join(work, "README"), "w") as fh:
        fh.write("hello\n")
    git(work, "add", "README")
    git(work, "commit", "--quiet", "-m", "first")
    return remote, work


before = checksum()

remote, work = new_pair("plain")
code, out = walls(work, "push", "--setup", remote, "main", "--yes")
report("a plain repository is pushed", code == 0 and git(remote, "rev-parse", "main") == git(work, "rev-parse", "main"), out)

remote, work = new_pair("lfs")
git(work, "lfs", "install", "--local")
git(work, "lfs", "track", "*.bin")
with open(os.path.join(work, "big.bin"), "wb") as fh:
    fh.write(os.urandom(200000))
git(work, "add", ".gitattributes", "big.bin")
git(work, "commit", "--quiet", "-m", "a large file")
code, out = walls(work, "push", "--setup", remote, "main", "--yes")
pointer = git(remote, "show", "main:big.bin", ok=False)
stored = os.path.isdir(os.path.join(remote, "lfs", "objects"))
report("Git LFS: the branch is pushed with the pointer file; the large file itself is NOT uploaded",
       code == 0 and pointer.startswith("version https://git-lfs") and not stored,
       out + f"\nremote holds LFS objects: {'yes' if stored else 'no'}")

remote, work = new_pair("sub")
lib_remote, lib_seed = new_pair("lib")
git(lib_seed, "push", "--quiet", lib_remote, "main")
git(lib_remote, "symbolic-ref", "HEAD", "refs/heads/main")
lib = os.path.join(work, "lib")
git(work, "submodule", "--quiet", "add", lib_remote, "lib")
git(work, "commit", "--quiet", "-m", "a submodule")


def move_submodule(name):
    """Commit a file in the submodule and record its new commit in the repository."""
    with open(os.path.join(lib, name), "w") as fh:
        fh.write("x\n")
    git(lib, "add", name)
    git(lib, "commit", "--quiet", "-m", f"in the submodule: {name}")
    git(work, "add", "lib")
    git(work, "commit", "--quiet", "-m", f"move the submodule on: {name}")
    return git(lib, "rev-parse", "HEAD")


first = git(lib_remote, "rev-parse", "main")
move_submodule("more")
code, out = walls(work, "push", "--setup", remote, "main", "--yes")
entry = git(remote, "ls-tree", "main", "lib", ok=False)
report("a submodule without a push clone: the branch is pushed, the submodule is named and its commits are left",
       code == 0 and entry.startswith("160000 commit") and "walls has no push clone for it" in out
       and git(lib_remote, "rev-parse", "main") == first, out)
code, out = walls(os.path.join(work, "lib"), "push", "--setup", remote, "main", "--yes")
report("inside the submodule (.git is a file): refused, naming --submodule",
       code != 0 and "is a file" in out and "--submodule PATH" in out, out)
# a box points what it can write at another repository; the address walls uses is the one given to it
decoy = os.path.join(directory, "decoy.git")
git(directory, "init", "--quiet", "--bare", decoy)
git(work, "config", "submodule.lib.url", decoy)
git(lib, "config", "remote.origin.url", decoy)
planted = os.path.join(directory, "hook-ran")
hooks = os.path.join(git(lib, "rev-parse", "--absolute-git-dir"), "hooks")
code, out = walls(work, "push", "--setup", lib_remote, "--submodule", "lib")
report("the submodule gets a push clone of its own, to the address given", code == 0 and "branch main" in out, out)
tip = move_submodule("again")
os.makedirs(hooks, exist_ok=True)
for name in ("pre-push", "reference-transaction", "post-upload-pack"):
    with open(os.path.join(hooks, name), "w") as fh:
        fh.write(f"#!/bin/sh\ntouch {planted}\n")
    os.chmod(os.path.join(hooks, name), 0o755)
code, out = walls(work, "push", "main", "--yes")
report("a submodule with a push clone: its commits are pushed, then the branch; no hook of it runs, "
       "nothing reaches the address a box wrote",
       code == 0 and git(lib_remote, "rev-parse", "main") == tip
       and git(remote, "rev-parse", "main") == git(work, "rev-parse", "main")
       and git(decoy, "for-each-ref") == "" and not os.path.exists(planted), out)
code, out = walls(work, "push", "main", "--yes")
report("again: nothing to push", code == 0 and "nothing to push" in out, out)

remote, work = new_pair("wt")
tree = os.path.join(directory, "wt-linked")
git(work, "worktree", "add", "--quiet", "-b", "side", tree)
code, out = walls(tree, "push", "--setup", remote, "side", "--yes")
report("a linked worktree (.git is a file): refused, saying why", code != 0 and "is a file" in out, out)
code, out = walls(work, "push", "--setup", remote, "side", "--yes")
report("the branch of the linked worktree, pushed from the repository it belongs to",
       code == 0 and git(remote, "rev-parse", "side", ok=False) == git(work, "rev-parse", "side"), out)

remote, work = new_pair("link")
_, other = new_pair("other")
os.rename(os.path.join(work, ".git"), os.path.join(directory, "link-kept.git"))
os.symlink(os.path.join(other, ".git"), os.path.join(work, ".git"))
code, out = walls(work, "push", "--setup", remote, "main", "--yes")
report("a .git that is a link to another repository: refused, saying why", code != 0 and "is a link" in out
       and git(remote, "rev-parse", "--verify", "--quiet", "main", ok=False) == "", out)

report("the installed walls is unchanged", checksum() == before)
print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
