"""``walls fetch --complete``: git in a box brings in the file that ``walls fetch`` wrote.

A box can write ``.git/config`` and ``.git/hooks`` of the walled
repository, so git runs there in a box only.  This box is one of the
folder's own, with the folder's mounts, but it has no network and no Slurm
access: what git needs is in the file.

A host that cannot give a box a process namespace of its own, as many
cluster front ends, starts no such box.  There the same is done in a short
Slurm job.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

from . import config as C
from . import hostenv
from .launch import Launch, build_command, prepare, private_pid_supported, supervise

#: What the Slurm job asks for.
JOB = ("-t", "00:30:00", "--mem", "4G", "-J", "walls-fetch")

#: Run by bash in the box, in the top folder of the repository: FILE BRANCH TIP, or FILE alone for all branches.
#: A file written on one host can take a moment to be seen on another, so it waits for the one meant.
#: The branch is merged only when it is the one checked out.
SCRIPT = r"""
file=$1 branch=$2 tip=$3 tries=0
command -v git > /dev/null || { echo "There is no git in this box." >&2; exit 1; }
until git bundle list-heads "$file" 2> /dev/null | grep -q "^$tip"; do
    tries=$((tries + 1))
    if [ $tries -gt 60 ]; then echo "$file is not here, or not the one just written." >&2; exit 1; fi
    sleep 1
done
if [ -z "$branch" ]; then
    git fetch --no-recurse-submodules "$file" '+refs/remotes/origin/*:refs/remotes/origin/*' || exit 1
    rm -f "$file"
    echo "The branches are here as origin/NAME. Merge what you need in a box, for example: git merge origin/main"
    exit 0
fi
ref=refs/remotes/origin/$branch
git fetch --no-recurse-submodules "$file" "+$ref:$ref" || exit 1
rm -f "$file"
if ! git rev-parse --verify --quiet "refs/heads/$branch" > /dev/null; then
    git checkout -b "$branch" "$ref"
    exit
fi
now=$(git symbolic-ref --quiet --short HEAD)
if [ "$now" != "$branch" ]; then
    echo "Not merged: ${now:-no branch} is checked out, not $branch. The commits are here as origin/$branch."
    exit 0
fi
git merge --no-edit "$ref" && exit 0
if git rev-parse --verify --quiet MERGE_HEAD > /dev/null; then
    echo "The merge stopped at conflicts. In a box: solve them and commit, or undo it with git merge --abort." >&2
else
    echo "Not merged. The commits are here as origin/$branch." >&2
fi
exit 1
"""


def command(file: str, branch: str, tip: str) -> List[str]:
    """What is run in the box for *file*; *branch* and *tip* are empty for all branches."""
    return ["bash", "-c", SCRIPT, "walls-fetch", file, branch, tip]


def settings(cfg: C.Config) -> C.Config:
    """*cfg* for this box: without network, and so without GitHub, and without Slurm.

    A variable that read-only GitHub keeps out of a box (a GitHub token)
    stays out of this one, too.
    """
    from . import ghread

    cfg = C.merge(cfg, {"apptainer": {"network": "none"}, "slurm": {"enabled": False}})
    if cfg["github"]["read"] != "off":
        kept_out = ghread.refused_env_pass(cfg["shell"]["env_pass"])
        cfg["shell"]["env_pass"] = [name for name in cfg["shell"]["env_pass"] if name not in kept_out]
        cfg["github"]["read"] = "off"
    return cfg


def needs_job(cfg: C.Config) -> bool:
    """Whether the box has to be started in a Slurm job: this host starts none, there is srun, and no job yet."""
    return bool(cfg["apptainer"]["private_pid"] and not os.environ.get("SLURM_JOB_ID") and shutil.which("srun")
                and private_pid_supported() is False)


def in_box(cfg: C.Config, folder: str, file: str, branch: str, tip: str, identity: str = "") -> int:
    """Bring *file* in with a box in *folder*, and return git's exit code.

    Raises:
        LaunchError: If the box cannot be started.
    """
    launch: Launch = build_command(settings(cfg), Path(folder), command=command(file, branch, tip), identity=identity)
    prepare(launch)
    return supervise(launch.argv, env=launch.env())


def job_command(srun: str, folder: str, branch: str, tip: str) -> List[str]:
    """The srun command that runs ``walls fetch-complete`` of this walls for *folder*."""
    from .broker import package_parent

    code = "import sys; sys.path.insert(0, sys.argv.pop(1)); from walls.cli import main; main()"
    return [srun, *JOB, os.path.abspath(sys.executable), "-I", "-c", code, str(package_parent()), "fetch-complete",
            "--folder", folder, *(["--branch", branch, "--tip", tip] if branch else [])]


def in_job(folder: str, branch: str, tip: str) -> int:
    """Do `in_box` in a Slurm job, and return its exit code.

    Raises:
        HostProgramError: If there is no srun outside what boxes can write.
    """
    argv: Sequence[str] = job_command(hostenv.find("srun", [folder]), folder, branch, tip)
    env: Dict[str, Any] = dict(os.environ)          # as when the person types srun: the account, the walls home
    return subprocess.run(argv, cwd="/", env=env, stdin=subprocess.DEVNULL).returncode
