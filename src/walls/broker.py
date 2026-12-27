"""The Slurm broker: runs outside a box and submits jobs on its behalf.

A box cannot reach Slurm itself (it has neither the commands nor the munge
socket).  walls stays alive as the parent of a box; when ``slurm.enabled``
is set it also runs a broker meanwhile.  Small commands in the box (``sbatch``,
``squeue``, ...; see `walls.shim`) send their arguments over a unix socket;
the broker checks them against the policy in `walls.slurm` and runs the real
Slurm command with a command line it builds itself.

Three rules hold for everything in this module:

* No program is looked up on ``PATH``: every one is an absolute path
  resolved when the box starts (`resolve_tools`).
* No path named by a box is opened, resolved or listed here.  The box sends
  the text of its script; the job opens its files inside its own box.
* A submitted job does not run the user's script directly.  It runs a fixed
  wrapper that starts ``walls job-run``, which starts a box with the same
  mounts as the submitting box and no Slurm access (see `job_argv`).
"""

from __future__ import annotations

import base64
import dataclasses
import datetime
import fcntl
import getpass
import hashlib
import json
import os
import re
import secrets
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from . import hostenv, shim, slurm, walled
from . import config as C
from .config import Config, cache_dir, walls_home
from .launch import Launch, LaunchError, RCFILE_IN_BOX, fresh_session_keyring, supervise, write_info
from .info import CLAUDE_IN_BOX, INFO_IN_BOX
from .shellenv import _is_within

#: Where the broker's socket folder and the commands appear in a box.
RUN_IN_BOX = "/walls/slurm/run"
BIN_IN_BOX = "/walls/slurm/bin"
#: Where a job's script and environment files appear in the job's box.
JOB_SCRIPT_IN_BOX = "/walls/job/script"
JOB_ENV_IN_BOX = "/walls/job/env"
JOB_VARS_IN_BOX = "/walls/job/vars"

#: The Slurm commands the broker runs.
TOOLS = ("sbatch", "squeue", "scancel", "sacct", "sinfo", "scontrol")

#: Limits on what one connection may send.
MAX_REQUEST = 8 * 1024 * 1024
MAX_ARGS = 4096
MAX_CONNECTIONS = 8
READ_TIMEOUT = 60.0
#: Longest a Slurm command may take before the broker gives up on it.
COMMAND_TIMEOUT = 120.0
#: Exit code the broker gives a Slurm command it stopped waiting for.
TIMED_OUT = 124
#: Exit code for a command that wrote more than `MAX_OUTPUT`.
TOO_MUCH = 125
#: The most one Slurm command may write (each of stdout and stderr).  A
#: squeue --json record of one job is about 8 KiB here.
MAX_OUTPUT = 64 * 1024 * 1024
#: Seconds a client may spend sending one request and its script, in all.
REQUEST_DEADLINE = 120.0
#: Longest text of one argument, and most arguments, kept per request in ``broker.log``.
LOG_ARG, LOG_ARGS = 200, 40
#: Largest part of a job's wrapper log that ``walls-job-log`` returns.
MAX_LOG = 256 * 1024
#: ``broker.log`` is moved aside (one old copy is kept) when it is larger than this.
MAX_BROKER_LOG = 1024 * 1024
#: Seconds between two looks at a job that ``sbatch --wait`` waits for: first and longest.
WAIT_POLL = (5.0, 30.0)
#: Longest wait for the per-user lock.  Longer than the longest proper hold
#: (three Slurm commands), so that a slow controller does not turn a waiting
#: submission into a refusal, while a stopped holder does not block every box.
LOCK_WAIT = 3 * COMMAND_TIMEOUT + 60.0
#: Seconds during which a request is not submitted again after the same
#: request ended without walls knowing whether a job exists.
UNSETTLED_FOR = 600.0
#: The read-back after a submission: how often squeue is asked, how long
#: each try may take, and the pause between tries (seconds).
READ_BACK_TRIES = 3
READ_BACK_TIMEOUT = 20.0
READ_BACK_PAUSE = 2.0
#: What `Broker._read_back` returns when squeue did not answer.
UNREAD = "\0unread"
#: The file in a job folder that says, once and for all, whether the job may
#: run its script, and the text of one that says it may not.
CLAIM = "claim"
ABANDONED = "abandoned"
#: In the folder of a job of a group (``sbatch --group``) from its submission,
#: held, until the group is released.  A live job that still has it after
#: `GROUP_HELD_FOR` seconds is of a group whose broker died before the
#: release: the next count gives it up.
GROUP_HELD = "group-held"
GROUP_HELD_FOR = 1800.0
#: Longest a group may hold the ledger lock, in seconds: shorter than `LOCK_WAIT`, so that another
#: box waiting for the lock gets it and is not told that the lock is stuck.  A line is submitted
#: only when one more `sbatch` (at most `COMMAND_TIMEOUT`) still fits.
GROUP_LOCK_FOR = LOCK_WAIT - 60.0
#: Memory a job gets per CPU when it asks for none, in megabytes (see `walls.slurm.plan_sbatch`).
DEFAULT_MEM_PER_CPU = 1024
#: Where a refusal points for the numbers behind it.
SEE_LIMITS = " 'walls-limits' prints the limits and what is left of them."
#: What ``walls-limits --help`` prints.
LIMITS_HELP = """\
usage: walls-limits

Prints what may be submitted to Slurm from this box and how much of it is
left, one key=value per line. The first line is format=1. Later versions of
walls only add keys, so read the keys by name and skip those you do not know.
Counts are whole numbers. A value holds only letters, digits and . _ + , : -
and can be empty.

  max_jobs                       most pending and running jobs from the boxes of this
                                 walled folder (each task of an array counts)
  live_jobs                      how many there are now
  user_max_jobs                  the same limit for the boxes of all your folders together
  user_live_jobs                 how many there are now
  jobs_left                      how many jobs can be added now (the smaller remainder)
  max_submissions_per_day        most sbatch calls a day from this folder's boxes
                                 (an array is one submission)
  submissions_today              how many were made today
  user_max_submissions_per_day   the same limit for all your folders together
  user_submissions_today         how many were made today
  submissions_left               how many more can be made today (the smaller remainder)
  max_tasks_per_submission       most tasks one sbatch call can ever submit
  max_array                      most tasks in one array (a number of tasks, not an index)
  max_time_s                     longest time limit of a job, in seconds
  default_time_s                 time limit of a job that asks for none, in seconds
  max_cpus                       most CPUs of a job (tasks times CPUs per task)
  max_mem_mb                     most memory of a job, in MiB
  default_mem_mb_per_cpu         memory per CPU of a job that asks for none, in MiB
                                 (never more than max_mem_mb in all)
  account                        the account every job is charged to; empty: your default
  partitions                     the partitions a job may name, separated by commas;
                                 empty: only the default partition, by naming none
  day_ends_s                     seconds until the daily counts start again
  day_ends                       that moment, in UTC

The limits are those in force when this box was started; they are set on the
host and cannot be changed from a box. When the jobs cannot be listed, the
six keys with counts (live_jobs, user_live_jobs, jobs_left, submissions_today,
user_submissions_today, submissions_left) are left out and the exit code is 75.

When walls refuses an sbatch, one line of its stderr starts with
  walls: refused (later):     may work after waiting (jobs_left)       exit code 75
  walls: refused (tomorrow):  may work after day_ends                  exit code 76
  walls: refused (never):     not unless the request or the limits change   77
  walls: unknown:             a job may exist: look with squeue first       74
Go by that line: with sbatch --wait the exit code can be the job's own.
"""
#: The keys of ``walls-limits`` in the order they are printed.  Append only:
#: no key is renamed, removed or given another meaning.
LIMITS_KEYS = (
    "format", "max_jobs", "live_jobs", "user_max_jobs", "user_live_jobs", "jobs_left",
    "max_submissions_per_day", "submissions_today", "user_max_submissions_per_day", "user_submissions_today",
    "submissions_left", "max_tasks_per_submission", "max_array", "max_time_s", "default_time_s", "max_cpus",
    "max_mem_mb", "default_mem_mb_per_cpu", "account", "partitions", "day_ends_s", "day_ends")
#: Everything a value of ``walls-limits`` must not hold (a shell reads the lines).
_LIMITS_UNSAFE = re.compile(r"[^A-Za-z0-9._+,:-]")
#: What a job prints when its claim does not let it run.
GIVEN_UP = "walls: this job was given up by the broker; nothing was run"

_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9._/+-]+$")

#: Variables of a job that are passed into its box.
_SLURM_PASS_RE = re.compile(
    r"^SLURM_(JOB_ID|JOBID|JOB_NAME|JOB_PARTITION|JOB_ACCOUNT|JOB_NODELIST|NODELIST|"
    r"JOB_NUM_NODES|NNODES|JOB_CPUS_PER_NODE|CPUS_ON_NODE|CPUS_PER_TASK|NTASKS|NPROCS|"
    r"MEM_PER_NODE|MEM_PER_CPU|ARRAY_[A-Z_]+|JOB_START_TIME|JOB_END_TIME|"
    r"SUBMIT_HOST|CLUSTER_NAME|RESTART_COUNT)$")


# --------------------------------------------------------------------------
# Locations and enable-time checks
# --------------------------------------------------------------------------

def ledger_root() -> Path:
    """The folder that holds everything about jobs submitted from boxes.

    It is per user (``~/.walls/slurm``), never visible in a box, and on a
    file system the compute nodes share.
    """
    return Path(os.path.realpath(walls_home())) / "slurm"


def resolve_tools(cfg: Config) -> Dict[str, str]:
    """Return the real absolute paths of the Slurm commands.

    They are looked for in ``slurm.bin_dir`` only, never on ``PATH``: a
    ``PATH`` can contain folders a box may write to.

    Raises
    ------
    LaunchError
        If a command is missing.
    """
    bin_dir = cfg["slurm"]["bin_dir"]
    tools: Dict[str, str] = {}
    for name in TOOLS:
        path = os.path.join(bin_dir, name)
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            raise LaunchError(
                f"Slurm access is on (slurm.enabled) but {path} was not found. If Slurm is installed "
                "elsewhere, set it with 'walls config set slurm.bin_dir DIR --global'; "
                "to start a box without Slurm access, use 'walls run --no-slurm'.")
        tools[name] = os.path.realpath(path)
    return tools


def package_parent() -> str:
    """The folder that contains the ``walls`` package (real path)."""
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def check_safe(launch: Launch, tools: Dict[str, str], apptainer: str, cfg: Optional[Config] = None) -> None:
    """Refuse Slurm access when a box could change what runs outside it.

    Every program that a job runs outside a box (Python, walls itself, the
    Slurm commands, Apptainer) and the image must lie outside what the box
    can write.  The munge socket must not be mounted, and the ledger path
    must be plain enough to pass through the site's submit filters.

    Raises
    ------
    LaunchError
        With the offending path and what to do about it.
    """
    writable = [str(launch.cwd)] + [m for m, mode in launch.mounts.items() if mode == "rw"]
    if cfg is not None:
        # The box home and the boxes' scratch folders are writable from a box
        # too, and so is every folder walled before: all boxes share the box
        # home, so what another folder's box prepared counts as well.
        writable = list(dict.fromkeys([*writable, *walled.places(cfg)]))
    trusted = {
        "the Python that runs walls": os.path.realpath(sys.executable),
        "the Python that runs walls (as started)": os.path.abspath(sys.executable),
        "the folder walls is installed in": package_parent(),
        "Apptainer": apptainer,
        "the image": os.path.realpath(launch.image),
    }
    trusted.update({f"the Slurm command {k}": v for k, v in tools.items()})
    for what, path in trusted.items():
        # a link on the way to the program, and folders known only by their scratch folder
        place = walled.writable_place(path, cfg, also=writable) if cfg is not None and path else None
        if place:
            raise LaunchError(
                f"Slurm access is on (slurm.enabled), but {what} ({path}) is inside or reached through {place}, "
                "which a box can write to. A job submitted from the box runs that program outside any "
                "box, so this would let the box out. Start the box without Slurm access "
                "('walls run --no-slurm'), or use a walls that is installed outside this folder.")
        for w in writable:
            # either way round: a writable folder inside an installation changes it too
            if path and (_is_within(path, w) or (w != str(launch.cwd) and _is_within(w, path) and
                                                  os.path.isdir(path))):
                raise LaunchError(
                    f"Slurm access is on (slurm.enabled), but {what} ({path}) is inside or around {w}, which the "
                    "box can write to. A job submitted from the box runs that program outside any box, "
                    "so this would let the box out. Start the box without Slurm access "
                    "('walls run --no-slurm'), or use a walls that is installed outside this folder.")
    for m in launch.mounts:
        for folder in auth_socket_folders(tools):
            if _is_within(folder, m) or _is_within(m, folder):
                raise LaunchError(
                    f"Slurm access is on (slurm.enabled), but the mount {m} would put the munge socket "
                    f"({folder}) in the box, which gives the box Slurm access without any limit. Remove the "
                    "mount or use 'walls run --no-slurm'.")
    root = str(ledger_root())
    if not _SAFE_PATH_RE.fullmatch(root):
        raise LaunchError(
            f"Slurm access is on (slurm.enabled), but the path of the walls folder ({root}) has "
            "characters other than letters, digits and . _ / + -. It is passed to sbatch, and some "
            "sites hand it to a shell. Set WALLS_HOME to a plainer path or use 'walls run --no-slurm'.")


#: Where the munge socket is unless the site says otherwise.
MUNGE_FOLDERS = ("/run/munge", "/var/run/munge")
_auth_folders: Dict[str, Tuple[str, ...]] = {}


def auth_socket_folders(tools: Dict[str, str],
                        run: Optional[Callable[[List[str]], Tuple[int, bytes, bytes]]] = None) -> Tuple[str, ...]:
    """The folders that hold the socket Slurm's commands authenticate through.

    The usual two, and the folder of ``socket=`` in the site's ``AuthInfo``
    when it names one (``scontrol show config``, asked once per walls
    process).  If scontrol does not answer, the usual two alone.
    """
    scontrol = tools.get("scontrol", "")
    if scontrol in _auth_folders and run is None:
        return _auth_folders[scontrol]
    folders = list(MUNGE_FOLDERS)
    try:
        code, out, _ = (run or (lambda argv: run_bounded(argv, clean_env(), "/", 20.0, 4 << 20)))(
            [scontrol, "show", "config"])
    except OSError:
        code, out = 1, b""
    if code == 0:
        for line in out.decode("utf-8", "replace").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "AuthInfo":
                m = re.search(r"(?:^|,)\s*socket=(/[^,\s]+)", value.strip())
                if m:
                    folders.append(os.path.dirname(os.path.normpath(m.group(1))) or "/")
    result = tuple(dict.fromkeys(f for f in folders if f != "/"))
    if run is None:
        _auth_folders[scontrol] = result
    return result


def wrapper_text(user_home: str, user: str) -> str:
    """The script every job from a box runs: it starts ``walls job-run``.

    Slurm gives the job no ``HOME``, ``PATH`` or ``USER`` (``--export=NIL``),
    so the script sets them.  Python runs isolated (``-I``): it ignores
    ``PYTHON*`` variables, the user site folder and the current folder.
    """
    code = "import sys; sys.path.insert(0, sys.argv.pop(1)); from walls.cli import walls; walls()"
    return (
        "#!/bin/bash\n"
        "# Written by walls. Runs a job submitted from a box inside a box of its own.\n"
        f"export HOME={shlex.quote(user_home)} USER={shlex.quote(user)} PATH=/usr/bin:/bin\n"
        + (f"export WALLS_HOME={shlex.quote(os.environ['WALLS_HOME'])}\n" if os.environ.get("WALLS_HOME") else "")
        + f"exec {shlex.quote(os.path.abspath(sys.executable))} -I -c {shlex.quote(code)} "
        f"{shlex.quote(package_parent())} job-run \"$1\"\n"
    )


_STUB = """#!/bin/sh
echo "$(basename "$0"): Slurm is not available inside a job submitted from a walls box" >&2
exit 1
"""


def ensure_ledger() -> Tuple[Path, Path, Path]:
    """Create the ledger folder with its wrapper and stub commands.

    Returns
    -------
    :
        ``(root, wrapper, stubs)``: the ledger folder, the wrapper script
        for this walls installation, and the folder of commands that a
        job's box gets in place of Slurm's.
    """
    root = ledger_root()
    (root / "jobs").mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    text = wrapper_text(os.path.expanduser("~"), getpass.getuser())
    wrapper = root / f"wrapper-{hashlib.sha1(text.encode()).hexdigest()[:10]}.sh"
    if not wrapper.exists():
        _write_atomic(wrapper, text, 0o700)
    stubs = root / "stubs"
    stubs.mkdir(exist_ok=True)
    for name in (*TOOLS, "srun", "salloc", "walls-limits"):
        if not (stubs / name).exists():
            _write_atomic(stubs / name, _STUB, 0o755)
    return root, wrapper, stubs


def _not_run(argv: Sequence[str], exc: OSError) -> NotRun:
    return NotRun(f"walls: cannot run {os.path.basename(argv[0])}: {exc.strerror or exc}\n".encode())


def _note_job_id(job_dir: Path, job_id: str) -> None:
    """Record a job's id in its folder if that is not done yet; failing is not an error.

    For the case that the ordinary write failed: without the id, the folder
    would count as one of a failed submission.
    """
    try:
        if not (job_dir / "jobid").exists():
            with open(job_dir / "jobid", "w") as fh:
                fh.write(job_id + "\n")
    except OSError:
        pass


def _now() -> float:
    """Seconds since the epoch (replaced in tests)."""
    return time.time()


def _touch_marks(done: Sequence[Tuple[str, Path]]) -> None:
    """Make the marks `GROUP_HELD` of a group's submitted jobs new again: its broker is alive and at work."""
    for _job_id, job_dir in done:
        try:
            os.utime(job_dir / GROUP_HELD)
        except OSError:
            pass


def _bare(text: str) -> str:
    """A refusal's text without the ``walls: sbatch: `` or ``sbatch: `` in front, for use inside another."""
    for lead in ("walls: sbatch: ", "sbatch: error: ", "sbatch: "):
        if text.startswith(lead):
            return text[len(lead):]
    return text


def _with_ids(option: str, ids: Dict[str, str]) -> str:
    """*option* with the stand-in ids of a group's earlier lines replaced by their job ids."""
    if option.startswith("--dependency="):
        for stand_in, job_id in ids.items():
            option = option.replace(stand_in, job_id)
    return option


def _without_stand_ins(option: str, stand_ins: Dict[str, int]) -> str:
    """*option* without the parts of a ``--dependency`` that name a stand-in id; "" if nothing is left."""
    if not option.startswith("--dependency="):
        return option
    parts = []
    for part in option[len("--dependency="):].split(","):
        kind, *ids = part.split(":")
        ids = [i for i in ids if i.split("_")[0] not in stand_ins]
        if ids:
            parts.append(":".join([kind, *ids]))
    return "--dependency=" + ",".join(parts) if parts else ""


def _group_mark_is_old(job_dir: Path) -> bool:
    """Whether the job folder has the mark `GROUP_HELD`, older than `GROUP_HELD_FOR`.

    A job of ``sbatch --group`` is submitted held and released when the
    whole group stands; its broker keeps the mark fresh until then and
    removes it after the release.  An old mark means the broker died on the
    way (see `Broker._left_held`).
    """
    try:
        return time.time() - (job_dir / GROUP_HELD).stat().st_mtime >= GROUP_HELD_FOR
    except OSError:
        return False


def create_claim(job_dir: Path, text: str) -> bool:
    """Try to make the claim of the job folder *job_dir* with *text*.

    The claim is made with ``link()``: it appears at once, with its text, and
    only if there is none yet.  So of a broker that gives a job up and the
    job starting meanwhile, exactly one gets its text in.

    Returns
    -------
    :
        True if this call made the claim, False if there was one already.

    Raises
    ------
    OSError
        If the folder is missing or cannot be written.
    """
    tmp = job_dir / f".claim.{socket.gethostname()}.{os.getpid()}.{secrets.token_hex(6)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    try:
        try:
            os.write(fd, (text + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(tmp, job_dir / CLAIM)
            return True
        except FileExistsError:
            # On NFS the answer to a link that was made can get lost and the
            # repeated call then finds the name taken: two names for the file say so.
            return os.stat(tmp).st_nlink == 2
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def claim_state(job_dir: Path) -> Tuple[str, str]:
    """What the claim of a job folder says.

    Returns
    -------
    :
        ``("none", "")`` without a claim, ``("started", job id)``,
        ``("abandoned", "")``, or ``("unreadable", "")`` for anything else.
    """
    try:
        text = (job_dir / CLAIM).read_text()
    except FileNotFoundError:
        return "none", ""
    except (OSError, ValueError):
        return "unreadable", ""
    if text == ABANDONED + "\n":
        return "abandoned", ""
    m = re.fullmatch(r"started (\d{1,18})\n", text)
    return ("started", m.group(1)) if m else ("unreadable", "")


def _today() -> str:
    """The day the daily counts are kept for, as ``YYYY-MM-DD``: the day in UTC.

    Brokers with different time zones (a front end and a compute node) then
    agree, and so does the clock in a box, which runs on UTC.
    """
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _write_atomic(path: Path, text: str, mode: int) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def make_run_dir(mounts: Sequence[str] = (), cfg: Optional[Config] = None) -> Path:
    """Create the private folder (node-local) for the socket and the commands.

    Parameters
    ----------
    mounts
        Host folders mounted in the box.  The run folder must not lie in
        one: the socket would then be reachable in every box with that
        mount, a job's box included.

    Raises
    ------
    LaunchError
        If the folder for temporary files is inside a mount.
    """
    base = os.environ.get("TMPDIR") or "/tmp"
    if not os.path.isdir(base) or len(base) > 60:
        base = "/tmp"
    real = os.path.realpath(base)
    place = walled.writable_place(base, cfg) if cfg is not None else None
    if place:
        raise LaunchError(
            f"Slurm access is on (slurm.enabled), but the folder for temporary files ({real}) is inside "
            f"{place}, which a box can write to. The Slurm commands walls makes for the box would lie "
            "where a box can change them. Set TMPDIR to a folder outside it, or use 'walls run --no-slurm'.")
    for m in mounts:
        if _is_within(real, m):
            raise LaunchError(
                f"Slurm access is on (slurm.enabled), but the folder for temporary files ({real}) is inside "
                f"the mount {m}. The broker's socket would be reachable from every box with that mount, "
                "also from a job's box. Remove the mount, set TMPDIR to a folder outside it, or use "
                "'walls run --no-slurm'.")
    run = Path(tempfile.mkdtemp(prefix="walls-slurm-", dir=base))
    (run / "run").mkdir()
    (run / "bin").mkdir()
    shim.install(run / "bin")
    return run


#: Said when Slurm access is not given to a box that shares the host's processes.
SHARED_PID_REFUSAL = (
    "A box that shares the host's processes gets no Slurm access: it could signal the programs "
    "walls runs for it, such as the squeue that checks a job against the limits. Start the box "
    "where it gets a process namespace of its own (on a compute node: 'srun --pty walls run'; with "
    "'--private-pid' if that was switched off), start it without Slurm access ('walls run --no-slurm'), "
    "or allow it: 'walls config set slurm.allow_shared_pid true' (for boxes of this folder; with --global for all folders).")

#: Where the probe reads the name of its process namespace.
_READLINK = "/usr/bin/readlink"


def pid_namespace_is_private(apptainer: str, image: os.PathLike, extra_args: Sequence[str] = (),
                             timeout: float = 120.0,
                             env: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    """Measure whether a box from *image* gets a process namespace of its own.

    The configuration says that a box is started with ``--pid``, but a site
    can make Apptainer ignore that.  So a program of the image prints the
    name of its process namespace, and that is compared with walls' own.
    The probe has the namespace flags of a box and nothing else of it: no
    home, no mounts and no ``PATH`` of the box, so that nothing a box wrote
    takes part, and it is run before the box is.  It is not remembered: the
    answer depends on the host walls is started on.

    Parameters
    ----------
    extra_args
        ``apptainer.extra_args``, which a box is started with too.

    Returns
    -------
    :
        ``(True, "")`` only when the probe ran, printed one name of the form
        ``pid:[N]`` and that differs from the name of walls' own namespace.
        Otherwise ``(False, why)``: the same name, a failure, a timeout or
        any other output all count as "not private".
    """
    try:
        ours = os.readlink("/proc/self/ns/pid")
    except OSError as exc:
        return False, f"cannot read walls' own process namespace: {exc}"
    cmd = [apptainer, "exec", "--userns", "--contain", "--cleanenv", "--no-mount", "bind-paths,hostfs",
           "--pid", "--ipc", *extra_args, os.path.realpath(str(image)), _READLINK, "/proc/self/ns/pid"]
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                             start_new_session=True, text=True, errors="replace",
                             env=env if env is not None else hostenv.build("box"))
    except subprocess.TimeoutExpired:
        return False, "the probe did not finish"
    except OSError as exc:
        return False, f"the probe could not be started: {exc}"
    theirs = res.stdout.strip()
    if res.returncode != 0:
        said = printable(" ".join(res.stderr.split()))[-300:]
        if _READLINK in said and "not found" in said or "no such file" in said.lower():
            return False, f"the image has no {_READLINK}, which the probe needs"
        return False, f"the probe failed: {said or 'exit code ' + str(res.returncode)}"
    if not re.fullmatch(r"pid:\[\d+\]", theirs):
        return False, "the probe gave no namespace name"
    if theirs == ours:
        return False, "a program in a box is in the host's process namespace, although --pid was given"
    return True, ""


def image_has_perl(apptainer: str, image: os.PathLike, timeout: float = 120.0,
                   env: Optional[Dict[str, str]] = None) -> bool:
    """Whether *image* has perl with the modules the Slurm commands need.

    The answer is remembered per image file (path, size and modification
    time) in the walls cache.
    """
    real = os.path.realpath(str(image))
    try:
        st = os.stat(real)
    except OSError:
        return False
    # The modules are part of the key, so an answer for another set of them is not reused.
    key = f"{real}|{st.st_size}|{st.st_mtime_ns}|{' '.join(shim.PERL_MODULES)}"
    cache_file = cache_dir() / "image-perl.json"
    try:
        cache = json.loads(cache_file.read_text())
    except (OSError, ValueError):
        cache = {}
    if key not in cache:
        cmd = [apptainer, "exec", "--userns", "--contain", "--cleanenv", "--no-mount", "bind-paths,hostfs",
               real, "perl", *shim.PERL_MODULES, "-e1"]
        try:
            # a session of its own: the image's program gets no terminal of ours
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                 start_new_session=True,
                                 env=env if env is not None else hostenv.build("box"))
        except (OSError, subprocess.SubprocessError):
            return False
        cache = {k: v for k, v in cache.items() if not k.startswith(real + "|")}
        cache[key] = res.returncode == 0
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(cache_file, json.dumps(cache), 0o600)
        except OSError:
            pass
    return bool(cache[key])


def clean_env() -> Dict[str, str]:
    """The environment for Slurm commands: built from scratch.

    Nothing of the job walls itself runs in (``SLURM_*``, ``SBATCH_*``)
    reaches a submission.
    """
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"), "USER": getpass.getuser(),
           "LANG": "C.UTF-8",
           "SLURM_BITSTR_LEN": "0"}  # squeue then prints the tasks of a pending array in full
    if os.environ.get("TZ"):
        env["TZ"] = os.environ["TZ"]
    return env


# --------------------------------------------------------------------------
# The broker
# --------------------------------------------------------------------------

#: Exit codes for the kinds of answer walls gives when it does not carry out
#: an ``sbatch`` (or ``walls-limits``) request.  ``later``: may work after
#: waiting.  ``tomorrow``: may work once the daily counts start again.
#: ``never``: not until the request or the configuration on the host changes.
#: ``unknown``: walls cannot say whether a job exists.
EXIT_CODES = {"later": 75, "tomorrow": 76, "never": 77, "unknown": 74}
#: The commands whose refusals carry a kind; the others exit with 1.
KINDED = ("sbatch", "walls-limits")
#: What exactly one line of stderr matches when walls refuses or cannot settle such a request.
REFUSAL_RE = re.compile(r"^walls: (refused \((later|tomorrow|never)\)|unknown): ", re.MULTILINE)


class Refused(Exception):
    """A request the broker does not carry out; the text goes to the box.

    Parameters
    ----------
    text
        What to tell the box.
    kind
        A key of `EXIT_CODES`, or None for a refusal that exits with 1 and
        the text as it is.
    """

    def __init__(self, text: str, kind: Optional[str] = None) -> None:
        super().__init__(text)
        self.kind = kind


class NoScript(Refused):
    """The box could not open the script file it was asked for."""


class NotRun(bytes):
    """The message for a Slurm command that could not be started (in place of its stderr)."""


def refusal_line(kind: str, text: str) -> bytes:
    """The text for the box for a refusal of *kind*: its first line carries the kind."""
    text = printable(text.rstrip("\n"), keep_newlines=True)
    if text.startswith("walls: "):
        text = text[len("walls: "):]
    prefix = "walls: unknown: " if kind == "unknown" else f"walls: refused ({kind}): "
    # Only the first line may read as a verdict: part of the text can come from the box.
    first, *rest = text.split("\n")
    rest = [" " + line if REFUSAL_RE.match(line) else line for line in rest]
    return ("\n".join([prefix + first, *rest]) + "\n").encode("utf-8", "replace")


def refusal(exc: Exception, cmd: str = "sbatch") -> Tuple[int, bytes, bytes]:
    """The exit code and text for the box when the request *cmd* is refused.

    For ``sbatch`` and ``walls-limits`` a refusal has a kind: one line of
    the text matches `REFUSAL_RE` and the exit code is that of the kind
    (`EXIT_CODES`).  A request walls' rules do not allow (`slurm.PolicyError`)
    is of the kind ``never``.  The other commands exit with 1 and the text
    as it is.
    """
    kind = getattr(exc, "kind", None)
    if isinstance(exc, slurm.PolicyError):
        kind = "never"
    if kind is None or cmd not in KINDED:
        return 1, b"", (str(exc).rstrip("\n") + "\n").encode("utf-8", "replace")
    return EXIT_CODES[kind], b"", refusal_line(kind, str(exc))


class LockTimeout(Exception):
    """The per-user lock was not obtained in time; the text names who holds it."""


def _lock_holder(root: Path) -> str:
    try:
        text = (root / "lock.holder").read_text().strip()
    except OSError:
        text = ""
    m = re.fullmatch(r"([A-Za-z0-9._-]{1,255}) (\d{1,10})", text)
    return f"process {m.group(2)} on {m.group(1)}" if m else "an unknown process"


@contextmanager
def ledger_lock(root: Path, wait: Optional[float] = None) -> Iterator[None]:
    """Hold the per-user lock of the ledger *root*.

    Parameters
    ----------
    root
        The ledger folder.
    wait
        Seconds to wait for the lock (default: `LOCK_WAIT`).

    Raises
    ------
    LockTimeout
        If another process holds the lock for longer than *wait*.  The
        order in which waiting processes get the lock is not fixed.
    """
    deadline = time.monotonic() + (LOCK_WAIT if wait is None else wait)
    delay = 0.01
    with open(root / "lock", "a") as fh:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockTimeout(_lock_holder(root)) from None
                time.sleep(delay)
                delay = min(delay * 2, 0.5)
        try:
            try:  # for the message of whoever waits too long
                _write_atomic(root / "lock.holder", f"{socket.gethostname()} {os.getpid()}\n", 0o600)
            except OSError:
                pass
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _masked(args: Sequence[str]) -> List[str]:
    """The arguments of an ``sbatch`` request as the log keeps them.

    The log is kept for long.  Of ``--export`` the names stay and the values
    go; of ``--wrap`` only the length stays.
    """
    def export(value: str) -> str:
        return ",".join(part.split("=", 1)[0] + "=..." if "=" in part else part for part in value.split(","))

    def wrap(value: str) -> str:
        return f"({len(value)} characters)"

    out: List[str] = []
    pending: Optional[Callable[[str], str]] = None
    for arg in args:
        if pending is not None:
            out.append(pending(arg))
            pending = None
        elif arg in ("--export", "--wrap"):
            out.append(arg)
            pending = export if arg == "--export" else wrap
        elif arg.startswith("--export="):
            out.append("--export=" + export(arg[9:]))
        elif arg.startswith("--wrap="):
            out.append("--wrap=" + wrap(arg[7:]))
        else:
            out.append(arg)
    return out


def run_bounded(argv: Sequence[str], env: Dict[str, str], cwd: str, timeout: float,
                limit: int, new_session: bool = False) -> Tuple[int, bytes, bytes]:
    """Run a command and return ``(exit code, stdout, stderr)``, with bounds on time and output.

    A command that writes more than *limit* bytes to either stream is
    killed, and the answer is `TOO_MUCH` with nothing of its output: a list
    of jobs that was cut off must never pass for the whole list, since the
    job counts rest on it.  One that takes longer than *timeout* seconds is
    killed and answered with `TIMED_OUT`.  With *new_session* it has no
    terminal.

    Raises
    ------
    OSError
        If the command cannot be started.
    """
    name = os.path.basename(argv[0])
    proc = subprocess.Popen(list(argv), env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=new_session)
    got: Dict[str, bytes] = {}
    over = threading.Event()

    def read(key: str, stream) -> None:
        data = bytearray()
        while True:
            chunk = stream.read1(65536)
            if not chunk:
                break
            data += chunk
            if len(data) > limit:
                over.set()
                proc.kill()
                break
        got[key] = bytes(data)

    readers = [threading.Thread(target=read, args=(k, s), daemon=True)
               for k, s in (("out", proc.stdout), ("err", proc.stderr))]
    for t in readers:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc.wait()
    for t in readers:
        t.join(5)       # a grandchild may keep a pipe open: its output is not waited for
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if over.is_set():
        return TOO_MUCH, b"", (f"walls: {name} wrote more than {limit >> 20} MiB, which a box cannot be "
                               "given; ask for less (job ids, a shorter time range)\n").encode()
    if timed_out:
        return TIMED_OUT, b"", f"walls: {name} did not answer in time\n".encode()
    return proc.returncode, got.get("out", b""), got.get("err", b"")


class Peer:
    """The other end of a request, for requests that take long (``sbatch --wait``).

    This one stands for a caller that is not a box: what is sent is kept in
    ``sent`` and the caller never goes away.
    """

    def __init__(self) -> None:
        self.sent: List[Tuple[bytes, bytes]] = []

    def send(self, out: bytes, err: bytes) -> bool:
        """Pass output on now, before the request is finished; False if it could not be sent."""
        self.sent.append((out, err))
        return True

    def gone(self, timeout: float) -> bool:
        """Wait up to *timeout* seconds; True if the caller went away meanwhile."""
        time.sleep(timeout)
        return False

    @contextmanager
    def idle(self) -> Iterator[None]:
        """Around a long wait: the request does not count as one in progress."""
        yield


class _SocketPeer(Peer):
    """A box's command on the other end of a connection."""

    def __init__(self, conn: socket.socket, slots: threading.BoundedSemaphore) -> None:
        super().__init__()
        self._conn, self._slots = conn, slots

    def send(self, out: bytes, err: bytes) -> bool:
        try:
            self._conn.sendall(b"".join(_chunks(out, err)))
            return True
        except OSError:
            return False

    def gone(self, timeout: float) -> bool:
        try:
            readable, _, _ = select.select([self._conn], [], [], timeout)
            # The command sends nothing while it waits, so readable means it closed.
            # A client that does send something is treated as gone as well:
            # otherwise it could make the broker ask Slurm without any pause.
            return bool(readable)
        except (OSError, ValueError):
            return True

    @contextmanager
    def idle(self) -> Iterator[None]:
        self._slots.release()
        try:
            yield
        finally:
            self._slots.acquire()


@dataclass
class Usage:
    """What counts toward the limits right now, for a box's folder and for all the user's boxes."""

    #: live jobs (array tasks counted) from the boxes of the box's walled folder
    live: int = 0
    #: live jobs from all the user's boxes
    user_live: int = 0
    #: today's submissions from the boxes of the box's walled folder
    today: int = 0
    #: today's submissions from all the user's boxes
    user_today: int = 0
    #: ids of live jobs that were given up; they are not counted
    ghosts: List[str] = field(default_factory=list)


#: Beside a job's emptied ``env``: the names of the variables it held (`forget_env`).
ENV_NAMES = "env.names"
ENV_FORGOTTEN = ("walls: this job was over, and the variables it was submitted with have been removed from "
                 "walls' records. It does not run again; submit it anew.")
#: Holds the time this version (one that keeps jobs apart by walled folder for
#: scancel, scontrol and walls-job-log) first ran on a ledger.
PER_FOLDER_SINCE = "per-folder-since"


def per_folder_since(root: Path, create: bool = False) -> Optional[float]:
    """When a broker of this version first started on the ledger *root* (None if not known)."""
    path = root / PER_FOLDER_SINCE
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        pass
    if not create:
        return None
    try:
        _write_atomic(path, f"{_now()}\n", 0o600)
    except OSError:
        return None
    return _now()


def _box_folder_of(job_dir: Path, job_id: str) -> Optional[str]:
    """The walled folder a live job counts for, from its ledger folder; None if that is not known."""
    try:
        folder = json.loads((job_dir / "spec.json").read_text()).get("box_folder")
        try:
            if (job_dir / "jobid").read_text().strip() != job_id:
                return None  # the folder belongs to another job than the comment says
        except FileNotFoundError:
            pass
    except (OSError, ValueError, AttributeError):
        return None
    return folder if isinstance(folder, str) else None


@dataclass
class JobTemplate:
    """What a job needs to start a box like the one that submitted it."""

    #: Apptainer command up to and including the image, without Slurm access.
    argv: List[str]
    rcfile_text: str
    #: Empty folder tree that must exist before the box starts (or None).
    scaffold: Optional[str]
    #: The mounts that come from the host ``PATH``: a job leaves one out if
    #: it has changed by the time the job starts; any other change fails the job.
    path_mounts: List[str] = field(default_factory=list)
    #: The setting ``launch.allow_shared_keyring`` when the box was started.
    #: A job cannot read the configuration, so it is carried in its spec.
    allow_shared_keyring: bool = False


class Broker:
    """Serves the Slurm requests of one box.

    Parameters
    ----------
    limits
        The limits in force, a snapshot taken when the box starts.
    tools
        Real paths of the Slurm commands (see `resolve_tools`).
    template
        How to start a box for a job (see `JobTemplate`).
    run_dir
        The private folder with ``run/`` (for the socket) and ``bin/``.
    box_folder
        The walled folder the box was started for (its real path).  It comes
        from the host; nothing a box sends changes it.
    runner
        Runs a command and returns ``(exit code, stdout, stderr)``; replaced
        in tests.
    """

    def __init__(
        self,
        limits: slurm.Limits,
        tools: Dict[str, str],
        template: JobTemplate,
        run_dir: Path,
        runner: Optional[Callable[[List[str]], Tuple[int, bytes, bytes]]] = None,
        rate: float = 1.0,
        burst: int = 10,
        box_folder: str = "",
        not_for_jobs: Optional[Dict[str, str]] = None,
    ) -> None:
        self.limits = limits
        self.box_folder = box_folder
        #: Variables (name and value) of the box that are not handed to its jobs: with the network
        #: relay, the proxy variables that point at the relay, which the box of a job does not have.
        self.not_for_jobs = dict(not_for_jobs or {})
        self.tools = tools
        self.template = template
        self.run_dir = run_dir
        self.user = getpass.getuser()
        self.root, self.wrapper, self.stubs = ensure_ledger()
        self._run = runner or self._run_command
        self._rate, self._burst = rate, float(burst)
        self._tokens, self._stamp = float(burst), time.monotonic()
        self._bucket_lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._sock: Optional[socket.socket] = None
        self._closed = False
        self.wait_poll = WAIT_POLL

    # --- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Bind the socket and start serving in a background thread."""
        path = str(self.run_dir / "run" / "sock")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        os.chmod(path, 0o600)
        sock.listen(16)
        self._sock = sock
        per_folder_since(self.root, create=True)
        threading.Thread(target=self._accept, name="walls-broker", daemon=True).start()
        threading.Thread(target=self._prune, name="walls-prune", daemon=True).start()

    def _prune(self) -> None:
        """Remove old job folders; any failure leaves them for the next time."""
        try:
            with self._locked():
                live = self.live_jobs()
                prune(self.root, {j.job_id for j in live}, self.limits.keep_days,
                      numbers={j.number for j in live if j.ours})
        except Exception:
            pass

    def close(self) -> None:
        """Stop serving and remove the run folder."""
        self._closed = True
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def run_box(self, argv: Sequence[str], env: Optional[Dict[str, str]] = None) -> int:
        """Run the box as a child, serve it until it ends, and return its exit code.

        Signals are handled as for any box (see `walls.launch.supervise`).
        """
        try:
            return supervise(argv, env=env)
        finally:
            self.close()

    # --- plumbing ----------------------------------------------------------

    def _accept(self) -> None:
        assert self._sock is not None
        while not self._closed:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            if not self._slots.acquire(blocking=False):
                # the command is not known yet, so the kind is given whatever it is
                _reply(conn, EXIT_CODES["later"], b"",
                       refusal_line("later", "too many Slurm requests at once; try again"))
                conn.close()
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(READ_TIMEOUT)
            fh = _RequestReader(conn, REQUEST_DEADLINE)
            try:
                cmd, cwd, args, env = _read_request(fh)
            except Refused as exc:
                _reply(conn, EXIT_CODES["never"], b"", refusal_line("never", str(exc)))
                return

            def ask_script(question: str) -> str:
                conn.sendall(question.encode() + b"\n")
                return _read_script(fh)

            self._throttle()
            receipt: Dict[str, str] = {}
            code, out, err = self.answer(cmd, cwd, args, env, ask_script, _SocketPeer(conn, self._slots),
                                         receipt)
            self._log(cmd, args, code, err)
            if not _reply(conn, code, out, err) and receipt:
                # The box never learnt that its job was accepted and may well ask again.
                self._note_unsettled_locked(receipt["digest"], receipt["job_id"])
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self._slots.release()

    def _throttle(self) -> None:
        """Wait until the request rate allows another request (never refuses)."""
        while True:
            with self._bucket_lock:
                now = time.monotonic()
                self._tokens = min(self._burst, self._tokens + (now - self._stamp) * self._rate)
                self._stamp = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                wait = (1 - self._tokens) / self._rate
            time.sleep(wait)

    def _run_command(self, argv: List[str], timeout: float = COMMAND_TIMEOUT) -> Tuple[int, bytes, bytes]:
        try:
            return run_bounded(argv, clean_env(), str(self.root), timeout, MAX_OUTPUT)
        except OSError as exc:  # such as a command line too long to start the command with
            return 1, b"", _not_run(argv, exc)

    def _log(self, cmd: str, args: List[str], code: int, err: bytes) -> None:
        args = _masked(args) if cmd == "sbatch" else args
        shown = [printable(a[:LOG_ARG]) + ("..." if len(a) > LOG_ARG else "") for a in args[:LOG_ARGS]]
        if len(args) > LOG_ARGS:
            shown.append(f"... ({len(args) - LOG_ARGS} more)")
        entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "cmd": printable(cmd[:40]),
                 "args": shown, "exit": code}
        if code:
            text = err.decode("utf-8", "replace")
            entry["message"] = printable(text[:500], keep_newlines=True)
            kind = REFUSAL_RE.search(text)
            if kind:
                entry["kind"] = kind.group(2) or "unknown"
        log = self.root / "broker.log"
        try:
            with self._log_lock:
                if log.exists() and log.stat().st_size > MAX_BROKER_LOG:
                    os.replace(log, self.root / "broker.log.1")
                with open(log, "a") as fh:
                    fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the per-user lock: counting, submitting and recording are one step.

        Raises
        ------
        Refused
            If another process holds the lock for longer than `LOCK_WAIT`.
        """
        with ExitStack() as stack:
            try:
                stack.enter_context(ledger_lock(self.root))
            except LockTimeout as exc:
                raise Refused(
                    f"sbatch: the record of jobs from boxes has been locked by {exc} for over "
                    f"{LOCK_WAIT:.0f} seconds, so nothing was submitted. Try again later; if it stays like "
                    "this, that process is stuck and has to be looked at on the host.", kind="later") from exc
            yield

    # --- requests ----------------------------------------------------------

    def answer(self, cmd: str, cwd: str, args: List[str], env: List[Tuple[str, str]],
               ask_script: Callable[[str], str], peer: Optional[Peer] = None,
               receipt: Optional[Dict[str, str]] = None) -> Tuple[int, bytes, bytes]:
        """Carry out one request as `handle` does, but never raise.

        A refusal becomes the exit code and text for the box (see `refusal`),
        any other failure an "internal error" with exit code 1.
        """
        try:
            return self.handle(cmd, cwd, args, env, ask_script, peer, receipt)
        except (Refused, slurm.PolicyError) as exc:
            return refusal(exc, cmd)
        except Exception as exc:  # never let a request take the broker down
            return 1, b"", f"walls: internal error in the Slurm broker: {exc!r}\n".encode()

    def handle(self, cmd: str, cwd: str, args: List[str], env: List[Tuple[str, str]],
               ask_script: Callable[[str], str], peer: Optional[Peer] = None,
               receipt: Optional[Dict[str, str]] = None) -> Tuple[int, bytes, bytes]:
        """Carry out one request and return ``(exit code, stdout, stderr)``.

        *peer* is the caller, for the one request that takes long
        (``sbatch --wait``); see `Peer`.  Into *receipt*, if given, an
        accepted submission puts its ``digest`` and ``job_id``, for the
        caller that then fails to deliver the answer (see `UNSETTLED_FOR`).
        """
        if cmd in ("squeue", "sacct", "sinfo"):
            options = slurm.plan_query(cmd, args, self.user)
            code, out, err = self._run([self.tools[cmd], *options])
            if cmd != "sinfo" and code == 0 and any(o == "--json" or o.startswith("--json=") for o in options):
                # written again from the keys a box may see (see `slurm.JSON_JOB_KEYS`)
                out = slurm.filter_json(out.decode("utf-8", "replace")).encode()
            return code, out, err
        if cmd == "scancel":
            return self._scancel(args)
        if cmd == "sbatch":
            return self._sbatch(cwd, args, env, ask_script, peer or Peer(), {} if receipt is None else receipt)
        if cmd == "scontrol":
            return self._scontrol(args)
        if cmd == "walls-job-log":
            return self._job_log(args)
        if cmd == "walls-limits":
            return self._limits(args)
        raise Refused(f"walls: {cmd} is not available in a box")

    def live_jobs(self) -> List[slurm.LiveJob]:
        """The user's unfinished jobs, from Slurm.

        Raises
        ------
        Refused
            If squeue fails or its output cannot be read.  Submitting is
            then refused: the job limit rests on this count.
        """
        for _attempt in range(2):
            code, out, err = self._run([self.tools["squeue"], "--me", "--noheader", "--array",
                                        f"--format={slurm.JOBS_FORMAT}"])
            if code != 0:
                raise Refused("walls: could not list your jobs, so nothing was submitted or cancelled: "
                              + " ".join(err.decode("utf-8", "replace").split()), kind="later")
            try:
                live = slurm.parse_jobs(out.decode("utf-8", "replace"))
            except slurm.PolicyError as exc:
                raise Refused(f"walls: could not read the list of your jobs ({exc}); nothing was done",
                              kind="later") from exc
            marked = mark_ours(live, self._run, self.tools["squeue"], self.root)
            if marked is not None:
                return marked
            # a job ended between the two calls, most likely: both once more
        raise Refused("walls: could not tell which of your jobs are of this ledger (squeue --json did not "
                      "list them all); nothing was submitted or cancelled", kind="later")

    def _scancel(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        options, ids = slurm.plan_scancel(args)
        from_box = {j.job_id: j.number for j in self.live_jobs() if j.from_box and j.ours}
        for i in ids:
            base = i.split("_")[0]
            if base not in from_box:
                raise Refused(
                    f"scancel: error: job {i} is not a running or pending job submitted from a walls box; "
                    "only those can be cancelled from a box")
            self._check_folder("scancel", i, self.root / "jobs" / str(from_box[base]), base)
        return self._run([self.tools["scancel"], *options, *ids])

    def _check_folder(self, cmd: str, shown: str, job_dir: Path, base_id: str) -> None:
        """Refuse a job that another walled folder's box submitted.

        A box works on the jobs of its own walled folder only: ``scancel``,
        ``scontrol show job`` and ``walls-job-log``.  A job without a
        recorded folder (submitted by walls 0.3.x) is allowed for
        ``slurm.keep_days`` after this version first ran on the ledger
        (`per_folder_since`), so that boxes of the old version can be ended
        in peace; after that it is the user's to handle on the host.

        Raises
        ------
        Refused
        """
        folder = _box_folder_of(job_dir, base_id)
        if folder == self.box_folder:
            return
        if folder is None:
            try:
                has_record = "box_folder" in json.loads((job_dir / "spec.json").read_text())
            except FileNotFoundError:
                has_record = False
            except (OSError, ValueError, TypeError):
                has_record = True   # not readable: not a job of an old version, as far as walls can tell
            since = per_folder_since(self.root)
            if not has_record and since is not None and _now() - since < self.limits.keep_days * 86400:
                return
            raise Refused(f"{cmd}: job {shown} has no walled folder on record (it was submitted by an older "
                          "walls, or its record cannot be read), so it cannot be handled from a box. On the "
                          f"host: {'scancel ' + shown if cmd == 'scancel' else 'walls slurm jobs'}")
        raise Refused(f"{cmd}: job {shown} was submitted from the box of another walled folder; a box "
                      "handles the jobs of its own folder only")

    def _scontrol(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        options, job_id = slurm.plan_scontrol(args)
        job_dir = self._job_dir(job_id.split("_")[0])
        if job_dir is None:
            raise Refused(f"scontrol: job {job_id} was not submitted from a walls box; only those can be "
                          "shown in a box (squeue and sacct show all your jobs)")
        self._check_folder("scontrol", job_id, job_dir, job_id.split("_")[0])
        with open(job_dir / "spec.json") as fh:
            spec = json.load(fh)
        code, out, err = self._run([self.tools["scontrol"], *options, "show", "job", job_id])
        if code != 0:
            return code, b"", err
        text = slurm.rewrite_job_records(out.decode("utf-8", "replace"), spec, self.user)
        return 0, text.encode(), err

    def _job_index(self) -> Dict[str, Path]:
        """The ledger folders of the jobs boxes have submitted, by job id (without array task).

        One pass over the ledger: a request that looks up several ids builds
        this once.
        """
        index: Dict[str, Path] = {}
        for job_dir in (self.root / "jobs").iterdir():
            try:
                index[(job_dir / "jobid").read_text().strip()] = job_dir
            except OSError:
                # no id on record, but the job has started and left its id in the claim
                state, job_id = claim_state(job_dir)
                if state == "started":
                    index.setdefault(job_id, job_dir)
        index.pop("", None)
        return index

    def _job_dir(self, base_id: str) -> Optional[Path]:
        """The ledger folder of the job with this id (without array task), if a box submitted it."""
        return self._job_index().get(base_id)

    def _for_jobs(self, env: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """The box's environment without the variables that are the box's alone (`not_for_jobs`)."""
        return [(name, value) for name, value in env if self.not_for_jobs.get(name) != value]

    def _sbatch(self, cwd: str, args: List[str], env: List[Tuple[str, str]],
                ask_script: Callable[[str], str], peer: Peer,
                receipt: Dict[str, str]) -> Tuple[int, bytes, bytes]:
        if not cwd.startswith("/") or any(c in cwd for c in "\n\r\0"):
            raise Refused("walls: sbatch: the working directory is not an absolute path", kind="never")
        cmd = slurm.parse_sbatch(args)
        if "group" in cmd.options:
            return self._sbatch_group(cwd, args, cmd, env, ask_script, receipt)
        script: Optional[str] = None
        try:
            if cmd.source == "file":
                script = ask_script(f"want file {cmd.script_index}")
            elif cmd.source == "stdin":
                script = ask_script("want stdin")
        except NoScript as exc:  # the text is walls' own: what the box sent with it is not passed on
            raise Refused("sbatch: error: Unable to open file " + printable(cmd.script_path[:LOG_ARG]),
                          kind="never") from exc
        plan = slurm.plan_sbatch(cmd, script, self.limits)
        job_env = slurm.render_env_file(slurm.job_environment(plan.export, self._for_jobs(env)))
        warnings = "".join(w + "\n" for w in plan.warnings).encode()

        # --no-requeue: a job that Slurm starts again (after a node failure, or
        # requeued by hand) would run its whole time limit a second time
        # without being counted.  `started_before` is the other half.
        fixed = ["--export=NIL", "--no-requeue", "--nodes=1", f"--job-name={plan.job_name}"]
        self._check_fits(plan)
        if plan.test_only:
            # The same checks as for a submission, on what Slurm and the ledger say right
            # now: nothing is created or counted, so the lock is not needed.
            self._check_now(plan, self.live_jobs())
            code, out, err = self._run([self.tools["sbatch"], "--test-only", *fixed, *plan.options,
                                        f"--chdir={self.root}", str(self.wrapper), str(self.root)])
            return code, out, warnings + err

        digest = self._digest(cwd, args, script, env)
        #: what is left to do once the lock is released: jobs to cancel
        after: Dict[str, object] = {"ghosts": [], "abandoned": None}
        try:
            with self._locked():
                self._check_unsettled(digest)
                self._check_now(plan, self.live_jobs(), after["ghosts"])  # type: ignore[arg-type]
                job_id, number, job_dir, err = self._submit(cwd, plan, job_env, fixed, digest, after)
                if not job_id:
                    return number, b"", warnings + err  # Slurm's own refusal, with its exit code
        finally:
            self._cancel_given_up(after)
        problem = self._read_back(job_id)
        if problem is UNREAD:
            warnings += self._stop_unread(job_id, job_dir, digest)
        elif problem:
            self._stop_over_limit(job_id, job_dir, digest, problem)
        hint = (f"walls: messages from Slurm about this job (time limit, memory) are not in its output "
                f"file; see them with: walls-job-log {job_id}\n").encode()
        if plan.parsable:
            out, err = f"{job_id}\n".encode(), warnings + err
        else:
            out, err = f"Submitted batch job {job_id}\n".encode(), warnings + err + hint
        if not plan.wait:
            receipt.update(digest=digest, job_id=job_id)
            return 0, out, err
        if not peer.send(out, err):
            self._note_unsettled_locked(digest, job_id)
        return self._wait(job_id, peer)

    # --- several submissions that stand or fall together --------------------

    def _sbatch_group(self, cwd: str, args: List[str], cmd: slurm.SbatchCommand, env: List[Tuple[str, str]],
                      ask_script: Callable[[str], str], receipt: Dict[str, str]) -> Tuple[int, bytes, bytes]:
        """``sbatch --group FILE``: submit every line of FILE, or none.

        The lines are checked one by one as single submissions are, and
        together against the counts, before anything is submitted.  Then
        each is submitted held (``--hold``), so that none can start; when
        all are accepted and read back within the limits, they are released
        together.  If a line fails on the way, the lines before it are given
        up through their claims and cancelled: held, they have not started,
        so their scripts never run.  They still count as submissions.

        Raises
        ------
        Refused
            ``never`` for a line that can never be accepted (the line is
            named), ``later`` or ``tomorrow`` for the counts, ``unknown``
            when a job of the group may exist that could not be stopped.
        """
        extra = sorted(set(cmd.options) - {"group", "test-only", "parsable"})
        if extra or cmd.source != "stdin" or cmd.ignored:
            what = f"--{extra[0]}" if extra else (cmd.ignored[0] if cmd.ignored else "a script or --wrap")
            raise Refused(f"walls: sbatch: --group takes only --test-only and --parsable beside it, not {what}: "
                          "the options of a submission stand on its line of the group file", kind="never")

        def fetch(path: str, what: str) -> str:
            if not path or any(c in path for c in "\n\r\0") or len(path.encode("utf-8", "surrogateescape")) > 4096:
                raise Refused(f"walls: sbatch: {what} has a name that cannot be used", kind="never")
            try:
                asked = base64.b64encode(path.encode("utf-8", "surrogateescape")).decode("ascii")
                return ask_script("want path " + asked)
            except NoScript as exc:
                raise Refused("sbatch: error: Unable to open file " + printable(path[:LOG_ARG]),
                              kind="never") from exc

        text = fetch(cmd.options["group"] or "", "the group file")
        lines = slurm.parse_group(text)
        size = len(text.encode("utf-8", "surrogateescape"))
        fixed_all: List[List[str]] = []
        plans: List[slurm.SbatchPlan] = []
        envs: List[str] = []
        scripts: List[Optional[str]] = []
        warnings = b""
        for n, words in enumerate(lines, 1):
            try:
                words, named = slurm.group_refs(words, n)
                one = slurm.parse_sbatch(words)
                refused = [o for o in slurm.GROUP_LINE_REFUSED if o in one.options]
                if refused:
                    raise slurm.PolicyError(f"walls: sbatch: --{refused[0]} cannot stand on a line of a group")
                if one.source == "stdin":
                    raise slurm.PolicyError("walls: sbatch: the line names neither a script nor --wrap")
                script = fetch(one.script_path, "the script") if one.source == "file" else None
                size += len((script or "").encode("utf-8", "surrogateescape"))
                if size > slurm.MAX_GROUP_BYTES:
                    raise slurm.PolicyError("walls: sbatch: the group file and the scripts of its lines are "
                                            f"larger together than a group may be ({slurm.MAX_GROUP_BYTES >> 20} MiB)")
                plan = slurm.plan_sbatch(one, script, self.limits)
                # a stand-in id is walls' own: one that %N did not put there was written by the box
                allowed = {slurm.group_placeholder(k) for k in named}
                forged = [d for d in plan.dependencies if slurm.is_group_placeholder(d) and d not in allowed]
                if forged:
                    raise slurm.PolicyError(f"walls: sbatch: job {forged[0]} in --dependency is not a job id; "
                                            "name an earlier line of the group as %N")
                self._check_fits(plan)
            except (Refused, slurm.PolicyError) as exc:
                kind = "never" if isinstance(exc, slurm.PolicyError) else exc.kind
                raise Refused(f"walls: sbatch: line {n} of the group: {_bare(str(exc))}", kind=kind or "never") from exc
            plans.append(plan)
            scripts.append(script)
            envs.append(slurm.render_env_file(slurm.job_environment(plan.export, self._for_jobs(env))))
            fixed_all.append(["--export=NIL", "--no-requeue", "--nodes=1", f"--job-name={plan.job_name}"])
            warnings += "".join(f"{w} (line {n} of the group)\n" for w in plan.warnings).encode()
        stand_ins = {slurm.group_placeholder(n): n for n in range(1, len(plans) + 1)}
        outside = [d for plan in plans for d in plan.dependencies if d not in stand_ins]
        njobs = sum(plan.njobs for plan in plans)

        def check(live: List[slurm.LiveJob], ghosts: Optional[List[str]] = None) -> None:
            self._check_dependencies(list(dict.fromkeys(outside)), live)
            usage = self._usage(live)
            if ghosts is not None:
                ghosts.extend(usage.ghosts)
            self._check_counts(njobs, usage, submissions=len(plans))

        if "test-only" in cmd.options:
            check(self.live_jobs())
            said = b""
            for n, (plan, fixed) in enumerate(zip(plans, fixed_all), 1):
                # a dependency on an earlier line cannot be tried: that job does not exist
                options = [o for o in (_without_stand_ins(o, stand_ins) for o in plan.options) if o]
                code, _out, err = self._run([self.tools["sbatch"], "--test-only", *fixed, *options,
                                             f"--chdir={self.root}", str(self.wrapper), str(self.root)])
                said += b"".join(b"line %d of the group: %s\n" % (n, part) for part in err.splitlines())
                if code != 0:
                    return code, b"", warnings + said
            return 0, b"", warnings + said

        digest = self._digest(cwd, args, json.dumps([text, scripts]), env)
        after: Dict[str, object] = {"ghosts": [], "abandoned": None}
        done: List[Tuple[str, Path]] = []        # (job id, job folder) of the lines submitted so far
        failure: Optional[Tuple[int, bytes, Optional[Refused]]] = None
        slurm_said = b""
        try:
            with self._locked():
                locked_at = time.monotonic()
                self._check_unsettled(digest)
                check(self.live_jobs(), after["ghosts"])  # type: ignore[arg-type]
                for n, (plan, fixed, job_env) in enumerate(zip(plans, fixed_all, envs), 1):
                    if time.monotonic() - locked_at + COMMAND_TIMEOUT > GROUP_LOCK_FOR:
                        # other boxes wait for the lock: a group does not keep it longer than they wait
                        failure = (n, b"", Refused(
                            "Slurm answers too slowly for the whole group to be submitted in one go "
                            f"({time.monotonic() - locked_at:.0f} seconds for the checks and {n - 1} line(s))",
                            kind="later"))
                        break
                    ids = {stand_in: done[line - 1][0] for stand_in, line in stand_ins.items() if line <= len(done)}
                    real = dataclasses.replace(plan, options=[_with_ids(o, ids) for o in plan.options])
                    _touch_marks(done)
                    try:
                        job_id, number, job_dir, err = self._submit(cwd, real, job_env, [*fixed, "--hold"],
                                                                    digest, after, held=True)
                    except Refused as exc:
                        if getattr(exc, "job", None):
                            done.append(exc.job)        # type: ignore[attr-defined]  # it exists: given up below
                        failure = (n, b"", exc)
                        break
                    except Exception as exc:  # nothing was submitted for this line (see `_submit`)
                        failure = (n, b"", Refused(f"walls could not make the record of the job ({exc!r})",
                                                   kind="later"))
                        break
                    if not job_id:
                        failure = (number, err, None)      # Slurm's own refusal, with its exit code
                        failed_line = n
                        break
                    slurm_said += err
                    done.append((job_id, job_dir))
        finally:
            self._cancel_given_up(after)
        if failure is not None:
            code, err, exc = failure
            if exc is None:
                stopped = self._give_up_group(done, digest)
                return code, b"", (warnings + f"walls: sbatch: line {failed_line} of the group was not taken by "
                                   f"Slurm, so nothing of the group runs. {stopped}\n".encode() + err)
            raise self._group_refusal(f"line {code} of the group: {_bare(str(exc))}", exc.kind, done, digest)
        ids = [job_id for job_id, _ in done]
        try:
            for n, (job_id, job_dir) in enumerate(done, 1):
                _touch_marks(done)
                problem = self._read_back(job_id)
                if problem is UNREAD:
                    raise self._group_refusal(f"line {n} of the group: job {job_id} could not be checked against "
                                              "the limits as Slurm has it (squeue failed)", "later", done, digest)
                if problem:
                    raise self._group_refusal(f"line {n} of the group: job {job_id} is over a limit ({problem})",
                                              "never", done, digest)
            _touch_marks(done)
            try:
                code, _out, err = self._run([self.tools["scontrol"], "release", ",".join(ids)])
            except OSError as exc:
                code, err = 1, str(exc).encode()
            if code != 0:
                # some may be released and some not: what has not started is stopped, the rest is named
                shown = printable(err.decode("utf-8", "replace").strip()[:200]) or "no answer in time"
                raise self._group_refusal("the jobs of the group were submitted held, and Slurm did not release "
                                          f"them ({shown})", "later", done, digest)
            # A job given up meanwhile (by a count that took its mark for an old one) will never
            # run: the group does not stand, whatever the release said.
            gone = [job_id for job_id, job_dir in done if claim_state(job_dir)[0] == "abandoned"]
            if gone:
                raise self._group_refusal(f"job(s) {', '.join(gone)} of the group were given up while the group "
                                          "was being submitted", "later", done, digest)
        except Refused:
            raise
        except Exception as exc:  # whatever went wrong: no job of the group is left held and uncounted for
            raise self._group_refusal(f"walls failed while the group was checked and released ({exc!r})",
                                      "later", done, digest) from exc
        for _job_id, job_dir in done:
            try:
                (job_dir / GROUP_HELD).unlink()
            except OSError:
                pass
        if "parsable" in cmd.options:
            out = "".join(f"{i}\n" for i in ids).encode()
            hint = b""
        else:
            out = "".join(f"Submitted batch job {i}\n" for i in ids).encode()
            hint = ("walls: messages from Slurm about these jobs (time limit, memory) are not in their output "
                    f"files; see them with: walls-job-log JOBID\n").encode()
        receipt.update(digest=digest, job_id=",".join(ids))
        return 0, out, warnings + slurm_said + hint

    def _give_up_group(self, done: Sequence[Tuple[str, Path]], digest: str) -> str:
        """Give up the submitted jobs of a group that does not stand, and say what became of them.

        Each is given up through its claim, then all are cancelled.  A job
        whose claim says it started (it was released, by a release that
        failed half way) cannot be given up; it is cancelled and named, and
        the group is noted as a request whose outcome is not known.

        Returns
        -------
        :
            A sentence for the box.  It holds ``may have run`` when a job
            could not be stopped before it started.
        """
        if not done:
            return "No job of the group had been submitted."
        stopped: List[str] = []
        ran: List[str] = []
        for job_id, job_dir in done:
            try:
                gone = create_claim(job_dir, ABANDONED) or claim_state(job_dir)[0] == "abandoned"
            except OSError:
                gone = False
            (stopped if gone else ran).append(job_id)
        try:
            cancelled = self._run([self.tools["scancel"], *(i for i, _ in done)])[0] == 0
        except Exception:
            cancelled = False
        said = ""
        if stopped:
            said = (f"The job(s) of the group submitted before that ({', '.join(stopped)}) were stopped before "
                    "they ran" + ("" if cancelled else ", though Slurm did not cancel them yet: they will not "
                                  "run their scripts") + "; each counts as one of today's submissions.")
        if ran:
            self._note_unsettled_locked(digest, ran[0])
            said += (f" Job(s) {', '.join(ran)} of the group may have run: they had started before they could "
                     "be stopped. " + ("They were cancelled." if cancelled else
                                       f"They could not be cancelled; cancel them with: scancel {' '.join(ran)}"))
        return said.strip()

    def _group_refusal(self, reason: str, kind: Optional[str], done: Sequence[Tuple[str, Path]],
                       digest: str) -> Refused:
        """The refusal for a group that failed at *reason*, after its submitted jobs were given up."""
        said = self._give_up_group(done, digest)
        if "may have run" in said or kind == "unknown":
            ids = ", ".join(i for i, _ in done) or "none with a known id"
            if kind != "unknown":
                kind = "unknown"
            else:
                self._note_unsettled_locked(digest, done[0][0] if done else "")
            said += f" Jobs of the group that may exist: {ids}. Look with squeue before submitting it again."
        whole = "The group is given up." if kind == "unknown" else "Nothing of the group runs."
        return Refused(f"walls: sbatch: {reason}. {whole} {said}".rstrip(), kind=kind or "never")

    def _check_now(self, plan: slurm.SbatchPlan, live: List[slurm.LiveJob],
                   ghosts: Optional[List[str]] = None) -> None:
        """Check a submission against the user's live jobs and the counts.

        What can never be accepted (a dependency that is not allowed) is
        refused first, so that it is never answered with "later".  The ids
        of live jobs that were given up are added to *ghosts*, also when the
        submission is refused, for the caller to cancel.

        Raises
        ------
        Refused
            ``never``, ``later`` or ``tomorrow``.
        """
        self._check_dependencies(plan.dependencies, live)
        usage = self._usage(live)
        if ghosts is not None:
            ghosts.extend(usage.ghosts)
        self._check_counts(plan.njobs, usage)

    def _check_dependencies(self, dependencies: Sequence[str], live: List[slurm.LiveJob]) -> None:
        """Refuse (``never``) a job id in ``--dependency`` that is neither the user's nor from a box."""
        mine = {j.job_id for j in live}
        index: Optional[Dict[str, Path]] = None
        for dep in dependencies:
            if dep in mine:
                continue
            if index is None:  # read the ledger once, however many ids are named
                index = self._job_index()
            # a job from a box that has just ended is fine too, as it is for Slurm
            if dep not in index:
                raise Refused(f"walls: sbatch: job {dep} in --dependency is neither one of your pending "
                              "or running jobs nor a job submitted from a box", kind="never")

    def _submit(self, cwd: str, plan: slurm.SbatchPlan, job_env: str, fixed: List[str], digest: str,
                after: Dict[str, object], held: bool = False) -> Tuple[str, int, Path, bytes]:
        """Hand a checked submission to Slurm and record it.  The caller holds the lock.

        With *held* (a line of a group, submitted with ``--hold``) the job
        folder gets the mark `GROUP_HELD` before Slurm is asked.

        Returns
        -------
        :
            ``(job id, ledger number, job folder, Slurm's messages)``, or,
            when Slurm refused the job, ``("", its exit code, job folder,
            its messages)``.

        Raises
        ------
        Refused
            If the command could not be run, or did not answer in time (see
            `_settle`), or the job was accepted but could not be recorded.

        The job folder is removed again on every way out, unless Slurm took
        the job or the submission was given up through its claim.
        """
        try:
            number, job_dir = self._new_job_dir()
        except OSError as exc:
            raise Refused(f"sbatch: the record of jobs from boxes could not be written "
                          f"({exc.strerror or exc}), so nothing was submitted. This has to be looked at on "
                          "the host.", kind="later") from exc
        keep = False
        job_id = ""
        try:
            spec = {
                "version": 1,
                "argv": self.template.argv,
                "scaffold": self.template.scaffold,
                "path_mounts": list(self.template.path_mounts),
                "allow_shared_keyring": self.template.allow_shared_keyring,
                "cwd": plan.chdir if plan.chdir and plan.chdir.startswith("/") else
                       os.path.normpath(os.path.join(cwd, plan.chdir or ".")),
                "submit_dir": cwd,
                # the walled folder the job is counted under: the broker's own, never the request's
                "box_folder": self.box_folder,
                "args": plan.script_args,
                "output": plan.output, "error": plan.error, "input": plan.input, "append": plan.append,
                "job_name": plan.job_name,
                "script_path": plan.script_path,
            }
            _write_atomic(job_dir / "script", plan.script, 0o500)
            _write_atomic(job_dir / "env", job_env, 0o400)
            _write_atomic(job_dir / "rcfile", self.template.rcfile_text, 0o400)
            _write_atomic(job_dir / "spec.json", json.dumps(spec), 0o400)
            if held:
                _write_atomic(job_dir / GROUP_HELD, "", 0o600)
            log = "wrapper-%A_%a.log" if plan.is_array else "wrapper-%j.log"
            argv = [self.tools["sbatch"], "--parsable", *fixed, f"--chdir={job_dir}", f"--output={log}",
                    f"--error={log}", f"--comment={slurm.COMMENT_PREFIX}{number}", *plan.options,
                    str(self.wrapper), str(job_dir)]
            try:
                code, out, err = self._run(argv)
            except OSError as exc:
                code, out, err = 1, b"", _not_run(argv, exc)
            answer = out.decode("utf-8", "replace").strip().split(";")[0]
            if isinstance(err, NotRun):
                raise Refused(err.decode("utf-8", "replace"), kind="never")
            if code == TIMED_OUT:
                keep = True  # whatever the claim says, the folder stays: a late job looks for it
                answer, err = self._settle(job_dir, number, digest, after), b""
            elif code != 0 or not re.fullmatch(r"\d+", answer):
                return "", code or 1, job_dir, err
            job_id, keep = answer, True
            # The id first: a job whose folder has none is taken for a failed submission.
            _write_atomic(job_dir / "jobid", job_id + "\n", 0o400)
            self._count_submission()
        except Exception as exc:
            if not job_id:
                raise
            # Slurm has the job, so "it failed" would be wrong and invite a second submission.
            _note_job_id(job_dir, job_id)
            self._note_unsettled(digest, job_id)
            unrecorded = Refused(
                f"sbatch: job {job_id} was submitted, but walls could not record it ({exc!r}). Look "
                f"with 'squeue -j {job_id}' before submitting anything again.", kind="unknown")
            unrecorded.job = (job_id, job_dir)      # type: ignore[attr-defined]  # for a group, which gives it up
            raise unrecorded from exc
        finally:
            if not keep:
                shutil.rmtree(job_dir, ignore_errors=True)
        return job_id, number, job_dir, err

    def _settle(self, job_dir: Path, number: int, digest: str, after: Dict[str, object]) -> str:
        """Decide what became of a submission that Slurm did not answer in time.

        The claim of the job folder decides: if the broker gets ``abandoned``
        in, no task of the job will ever run its script; if a task was
        first, the job exists and its id is in the claim.

        Returns
        -------
        :
            The job id, if the job has started.

        Raises
        ------
        Refused
            ``later`` if the submission was given up (nothing ran, and the
            caller cancels the job if Slurm has it), ``unknown`` if the claim
            could neither be made nor read.
        """
        try:
            state, job_id = ("abandoned", "") if create_claim(job_dir, ABANDONED) else claim_state(job_dir)
        except OSError:
            state, job_id = "unreadable", ""
        if state == "abandoned":
            after["abandoned"] = number
            raise Refused("sbatch: Slurm did not answer in time, and the submission was given up. Nothing "
                          "ran and nothing of it will; it is safe to submit again.", kind="later")
        if state == "started":
            return job_id
        self._note_unsettled(digest, "")
        raise Refused("sbatch: Slurm did not answer in time, and walls could not settle whether the job was "
                      "submitted. Look with squeue before submitting it again.", kind="unknown")

    def _usage(self, live: List[slurm.LiveJob]) -> "Usage":
        """Count the live jobs and today's submissions, for this box's folder and for all boxes.

        A live job is a box's job only if its comment is exactly walls' with
        a ledger number.  It counts for the walled folder recorded in that
        job's folder (``box_folder`` in ``spec.json``), provided the job id
        recorded there, if any, is the job's.  Without such a record (a job
        of an older walls, a mismatch, a folder that cannot be read) it
        counts for the user only.  Jobs whose claim says ``abandoned`` never
        run their script: they are not counted, and are returned as ghosts
        for the caller to cancel.

        Raises
        ------
        Refused
            If the count of today's submissions cannot be read.
        """
        usage = Usage()
        jobs = self.root / "jobs"
        marked = sorted({job.job_id.split("_")[0] for job in live if job.number is not None and job.ours
                         and _group_mark_is_old(jobs / str(job.number))})
        held = self._held_now(marked) if marked else {}
        for job in live:
            if job.number is None:
                continue
            if not job.ours:
                # of another ledger of this user: one of the user's jobs, and
                # nothing of it is looked up here under its number
                usage.user_live += job.tasks
                continue
            job_dir = jobs / str(job.number)
            if claim_state(job_dir)[0] == "abandoned" or self._left_held(job.job_id, job_dir, held):
                usage.ghosts.append(job.job_id)
                continue
            usage.user_live += job.tasks
            if _box_folder_of(job_dir, job.job_id) == self.box_folder:
                usage.live += job.tasks
        _date, usage.user_today, folders = self._read_counts()
        usage.today = folders.get(self.box_folder, 0)
        return usage

    def _held_now(self, job_ids: Sequence[str]) -> Dict[str, bool]:
        """Ask Slurm, in one call, which of *job_ids* are held; ids it says nothing of are left out.

        A held job has priority 0, whatever reason Slurm shows for it (a
        held job with a dependency is shown differently by some versions);
        a job that was released has a priority above 0.  An array counts as
        held when all its tasks are.
        """
        try:
            code, out, _err = self._run([self.tools["squeue"], "--noheader", f"--jobs={','.join(job_ids)}",
                                         "--format=%F|%Q"])
        except OSError:
            return {}
        if code != 0:
            return {}
        held: Dict[str, bool] = {}
        for line in out.decode("utf-8", "replace").splitlines():
            job_id, _, priority = line.strip().partition("|")
            if job_id in job_ids and priority.strip().isdigit():
                held[job_id] = held.get(job_id, True) and int(priority) == 0
        return held

    def _left_held(self, job_id: str, job_dir: Path, held: Dict[str, bool]) -> bool:
        """Give up a job of a group that was never released; True if it was given up now.

        Only a job with an old mark (`_group_mark_is_old`) that Slurm still
        holds (*held*, from `_held_now`) is given up: its broker died
        between submitting and releasing, and nobody will release it.  A
        job with an old mark that is not held was released, and the mark was
        only not removed: it is removed now and the job is left alone.  When
        Slurm did not say, nothing is done.  The mark is looked at again
        before the job is given up: a broker that was only slow has made it
        new meanwhile.
        """
        if not _group_mark_is_old(job_dir):
            return False
        state = held.get(job_id.split("_")[0])
        if state is None:
            return False
        if not state:
            try:
                (job_dir / GROUP_HELD).unlink()
            except OSError:
                pass
            return False
        if not _group_mark_is_old(job_dir):
            return False
        try:
            return create_claim(job_dir, ABANDONED) or claim_state(job_dir)[0] == "abandoned"
        except OSError:
            return False

    def _check_counts(self, njobs: int, usage: "Usage", submissions: int = 1) -> None:
        """Refuse *submissions* submissions of *njobs* jobs together that the counts do not allow right now.

        Raises
        ------
        Refused
            ``later`` when a limit on live jobs is reached, ``tomorrow``
            when one on the day's submissions is.  Both the folder's and the
            user's limit are named when both are reached.
        """
        lim = self.limits
        over: List[str] = []
        how: List[str] = []
        if usage.live + njobs > lim.max_jobs:
            over.append(f"{usage.live} job(s) from this folder's boxes are pending or running and this would "
                        f"add {njobs}, over the folder's limit (slurm.max_jobs = {lim.max_jobs})")
            how.append(slurm.on_the_host("set slurm.max_jobs VALUE"))
        if usage.user_live + njobs > lim.user_jobs:
            over.append(f"{usage.user_live} job(s) from all your boxes are pending or running and this would "
                        f"add {njobs}, over the limit for all boxes together (slurm.user_max_jobs = "
                        f"{lim.user_jobs})")
            how.append(slurm.on_the_host("set slurm.user_max_jobs VALUE", global_only=True))
        if over:
            raise Refused("sbatch: " + "; and ".join(over) + "." + SEE_LIMITS + " Wait for jobs to finish, or "
                          "raise the limit: " + " And: ".join(how), kind="later")
        more = f" and this would add {submissions}, over" if submissions > 1 else ","
        if usage.today + submissions > lim.max_submissions_per_day:
            over.append(f"{usage.today} submissions were made from this folder's boxes today{more} the folder's "
                        f"limit (slurm.max_submissions_per_day = {lim.max_submissions_per_day})")
            how.append(slurm.on_the_host("set slurm.max_submissions_per_day VALUE"))
        if usage.user_today + submissions > lim.user_submissions_per_day:
            over.append(f"{usage.user_today} submissions were made from all your boxes today{more} the limit for "
                        f"all boxes together (slurm.user_max_submissions_per_day = "
                        f"{lim.user_submissions_per_day})")
            how.append(slurm.on_the_host("set slurm.user_max_submissions_per_day VALUE", global_only=True))
        if over:
            raise Refused("sbatch: " + "; and ".join(over) + "." + SEE_LIMITS + " The count starts again at "
                          "midnight UTC; wait until then, or raise the limit: " + " And: ".join(how),
                          kind="tomorrow")

    def _cancel_given_up(self, after: Dict[str, object]) -> None:
        """Cancel the jobs that were given up; the lock is not held, and failing is not an error.

        A job that is missed here (Slurm does not list it yet) is cancelled
        by the next submission that sees it, and never runs its script.
        """
        try:
            ghosts = list(after["ghosts"])  # type: ignore[call-overload]
            if after["abandoned"] is not None:
                ghosts += [j.job_id for j in self.live_jobs() if j.ours and j.number == after["abandoned"]]
            ghosts = list(dict.fromkeys(ghosts))[:100]
            if ghosts:
                self._run([self.tools["scancel"], *ghosts])
        except Exception:
            pass

    def _stop_unread(self, job_id: str, job_dir: Path, digest: str) -> bytes:
        """Stop a submitted job that could not be read back, unless it has started.

        The claim decides, as in `_stop_over_limit`.  With ``abandoned`` in,
        the job's script never runs.

        Returns
        -------
        :
            A warning for the box, when the job had started already and so
            goes on unchecked.

        Raises
        ------
        Refused
            ``later`` when the job was stopped before it ran, ``unknown``
            when the claim could neither be made nor read.
        """
        try:
            state = "abandoned" if create_claim(job_dir, ABANDONED) else claim_state(job_dir)[0]
        except OSError:
            state = "unreadable"
        if state == "started":
            return (f"walls: warning: job {job_id} could not be checked against the limits as Slurm has it "
                    "(squeue failed), and it has started\n").encode()
        cancelled = self._run([self.tools["scancel"], job_id])[0] == 0
        if state == "abandoned":
            raise Refused(
                f"walls: sbatch: job {job_id} could not be checked against the limits as Slurm has it (squeue "
                "failed), so it was stopped before it ran"
                + ("" if cancelled else ", though Slurm did not cancel it yet: it will not run its script")
                + ". It still counts as one of today's submissions. Submit it again later.", kind="later")
        self._note_unsettled_locked(digest, job_id)
        raise Refused(
            f"walls: sbatch: job {job_id} could not be checked against the limits, and walls could not settle "
            "whether it started. " + ("It was cancelled." if cancelled else
                                      f"It could not be cancelled; cancel it with: scancel {job_id}"),
            kind="unknown")

    def _stop_over_limit(self, job_id: str, job_dir: Path, digest: str, problem: str) -> None:
        """Stop a submitted job that Slurm holds with more than a limit allows; always raises.

        The claim decides here too: with ``abandoned`` in, the job's script
        never runs, whether or not Slurm cancels the job.
        """
        try:
            stopped = create_claim(job_dir, ABANDONED) or claim_state(job_dir)[0] == "abandoned"
        except OSError:
            stopped = False
        cancelled = self._run([self.tools["scancel"], job_id])[0] == 0
        if stopped:
            raise Refused(
                f"walls: sbatch: job {job_id} is over a limit ({problem}). It was stopped before it ran"
                + ("" if cancelled else ", though Slurm did not cancel it yet: it will not run its script")
                + ". It still counts as one of today's submissions.", kind="never")
        self._note_unsettled_locked(digest, job_id)
        raise Refused(
            f"walls: sbatch: job {job_id} is over a limit ({problem}) and started before it could be stopped. "
            + ("It was cancelled." if cancelled else f"It could not be cancelled; cancel it with: scancel {job_id}"),
            kind="unknown")

    # --- requests whose outcome is not known ----------------------------------

    def _digest(self, cwd: str, args: List[str], script: Optional[str], env: List[Tuple[str, str]]) -> str:
        """What makes two submissions the same request: folder, directory, arguments, script, environment."""
        text = json.dumps([self.box_folder, cwd, args, script, sorted(env)])
        return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()

    def _unsettled(self) -> Dict[str, dict]:
        """The requests of the last `UNSETTLED_FOR` seconds whose outcome is not known."""
        try:
            data = json.loads((self.root / "recent-unsettled.json").read_text())
            now = _now()
            return {k: v for k, v in data.items()
                    if isinstance(v, dict) and 0 <= now - float(v["time"]) < UNSETTLED_FOR}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _check_unsettled(self, digest: str) -> None:
        """Refuse a request that was made before with an outcome nobody knows.  The lock is held.

        Programs that retry a failed ``sbatch`` at once (gwf does) would
        otherwise submit a job twice.
        """
        entry = self._unsettled().get(digest)
        if entry is None:
            return
        ago = max(0, int(_now() - float(entry["time"])))
        job_id = str(entry.get("job_id") or "")
        what = f"as job {job_id}" if re.fullmatch(r"\d{1,18}", job_id) else "by Slurm"
        raise Refused(
            f"sbatch: an identical submission {ago} s ago may have been accepted {what}, so this one was not "
            f"submitted. Look with squeue; the same request is refused for {UNSETTLED_FOR / 60:.0f} minutes "
            "after it.", kind="unknown")

    def _note_unsettled(self, digest: str, job_id: str) -> None:
        """Remember a request whose outcome is not known.  The lock is held; failing is not an error."""
        try:
            data = self._unsettled()
            data[digest] = {"time": _now(), "job_id": job_id}
            _write_atomic(self.root / "recent-unsettled.json", json.dumps(data), 0o600)
        except OSError:
            pass

    def _note_unsettled_locked(self, digest: str, job_id: str) -> None:
        """`_note_unsettled` for a caller that does not hold the lock."""
        try:
            with ledger_lock(self.root):
                self._note_unsettled(digest, job_id)
        except (LockTimeout, OSError):
            pass

    def _wait(self, job_id: str, peer: Peer) -> Tuple[int, bytes, bytes]:
        """Wait for a job to end and return its exit code, as ``sbatch --wait`` does.

        The job is looked at every few seconds, less often as time passes.
        If the waiting command goes away the job is left running, as with
        Slurm's own ``sbatch --wait``.
        """
        delay, longest = self.wait_poll
        missing = 0
        with peer.idle():
            while missing < 6:
                if peer.gone(delay):
                    return 1, b"", b""
                delay = min(delay * 1.5, longest)
                code, out, _ = self._run([self.tools["squeue"], "--noheader", "--array", f"--jobs={job_id}",
                                          "--format=%T"])
                states = out.decode("utf-8", "replace").split()
                if code == 0 and states and not all(s in slurm.FINISHED_STATES for s in states):
                    missing = 0
                    continue
                # ended, or squeue no longer knows the job: the accounting record decides
                code, out, _ = self._run([self.tools["sacct"], "--noheader", "--parsable2", "--allocations",
                                          f"--user={self.user}", f"--jobs={job_id}", "--format=state,exitcode"])
                if code != 0:
                    continue  # Slurm does not answer: keep waiting, as sbatch --wait does
                text = out.decode("utf-8", "replace")
                final = slurm.final_exit_code(text)
                if final is not None:
                    return final, b"", b""
                # no record yet (it can come a little later) counts; an unfinished one does not
                missing = missing + 1 if not text.strip() else 0
        return 1, b"", (f"walls: sbatch: stopped waiting for job {job_id}: Slurm has no record of it; "
                        f"see: sacct -j {job_id}\n").encode()

    def _check_fits(self, plan: slurm.SbatchPlan) -> None:
        """Refuse a submission that no amount of waiting makes fit (the kind ``never``)."""
        lim = self.limits
        for value, key, user in ((lim.max_jobs, "max_jobs", False), (lim.user_jobs, "user_max_jobs", True),
                                 (lim.max_submissions_per_day, "max_submissions_per_day", False),
                                 (lim.user_submissions_per_day, "user_max_submissions_per_day", True)):
            if value == 0:
                raise Refused(f"sbatch: no jobs can be submitted from this box (slurm.{key} = 0)." + SEE_LIMITS
                              + " To change that, " + slurm.on_the_host(f"set slurm.{key} VALUE", global_only=user),
                              kind="never")
        if plan.njobs > min(lim.max_jobs, lim.user_jobs):
            user = lim.user_jobs < lim.max_jobs
            key, value = ("user_max_jobs", lim.user_jobs) if user else ("max_jobs", lim.max_jobs)
            raise Refused(
                f"sbatch: this submission is {plan.njobs} jobs, more than may be pending or running at once "
                f"(slurm.{key} = {value}), so it can never be accepted." + SEE_LIMITS
                + " Submit fewer tasks, or raise it: "
                + slurm.on_the_host(f"set slurm.{key} VALUE", global_only=user), kind="never")

    def _new_job_dir(self) -> Tuple[int, Path]:
        jobs = self.root / "jobs"
        number = max((int(p.name) for p in jobs.iterdir() if p.name.isdigit()), default=0)
        # Numbers are not used again after pruning: a job that Slurm still holds
        # must never find a newer submission under its number.
        counter = self.root / "last-job-number"
        try:
            number = max(number, int(counter.read_text()))
        except (OSError, ValueError):
            pass
        _write_atomic(counter, f"{number + 1}\n", 0o600)
        while True:
            number += 1
            try:
                (jobs / str(number)).mkdir(mode=0o700)
                return number, jobs / str(number)
            except FileExistsError:
                continue

    def _read_counts(self) -> Tuple[str, int, Dict[str, int]]:
        """Read the day's submissions from ``submissions.json``.

        The file is ``{"date": day, "count": n, "total": n, "folders":
        {walled folder: n}}``.  ``count`` equals ``total`` and is what an
        older walls reads; a file written by one has no ``total`` and no
        ``folders``.  The file is replaced in one step by its writers, so it
        can be read without the lock.

        Returns
        -------
        :
            ``(day, submissions from all boxes, submissions per walled
            folder)``.  The day is the stored one if that is today or later
            (it is never moved back), otherwise today with nothing counted.

        Raises
        ------
        Refused
            ``later`` if the file could not be read in three tries, ``never``
            if what it holds cannot be understood.
        """
        path = self.root / "submissions.json"
        today = _today()
        for attempt in range(3):
            try:
                data = json.loads(path.read_text())
                date = data["date"]
                total = int(data["total"] if "total" in data else data["count"])
                folders = data.get("folders", {})
                if (not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or total < 0
                        or not isinstance(folders, dict)
                        or not all(isinstance(v, int) and v >= 0 for v in folders.values())):
                    raise ValueError("unexpected content")
                break
            except FileNotFoundError:
                return today, 0, {}
            except OSError as exc:
                # Another broker replaces the file while it is read (a stale handle on NFS):
                # that passes, and is no reason to tell anybody to delete the file.
                if attempt == 2:
                    raise Refused(f"sbatch: the count of today's submissions could not be read "
                                  f"({exc.strerror or exc}), so nothing was submitted. Try again.",
                                  kind="later") from exc
                time.sleep(0.05 * (attempt + 1))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise Refused(
                    f"walls: sbatch: the count of today's submissions ({path}) cannot be read, so nothing "
                    "was submitted and nothing will be until it is repaired on the host: delete the file "
                    "there to start the count again.", kind="never") from exc
        if date < today:
            return today, 0, {}
        return date, total, folders

    def _count_submission(self) -> None:
        """Count one submission for this box's folder and for the user.  The lock is held."""
        date, total, folders = self._read_counts()
        folders = {**folders, self.box_folder: folders.get(self.box_folder, 0) + 1}
        data = {"date": date, "count": total + 1, "total": total + 1, "folders": folders}
        _write_atomic(self.root / "submissions.json", json.dumps(data), 0o600)

    def _read_back(self, job_id: str) -> Optional[str]:
        """Check a submitted job against the limits, as Slurm now has it.

        A site's submit filter on the controller can change a job after
        walls checked it.  Returns what is over a limit, None, or `UNREAD`.

        A job that Slurm no longer lists (it is over already) passes.  A
        squeue that fails is another matter: a box that shares the host's
        processes can make it fail.  It is asked `READ_BACK_TRIES` times,
        each with a short time limit, and `UNREAD` says that none answered.
        Not looked at: partition, account, QOS, generic resources, and
        memory in a form walls does not read.
        """
        argv = [self.tools["squeue"], "--noheader", f"--jobs={job_id}", "--format=%l|%C|%D|%m"]
        for attempt in range(READ_BACK_TRIES):
            if attempt:
                time.sleep(READ_BACK_PAUSE)
            if getattr(self._run, "__func__", None) is Broker._run_command:
                code, out, err = self._run_command(argv, READ_BACK_TIMEOUT)
            else:
                code, out, err = self._run(argv)   # a stand-in, in tests
            if code == 0:
                break
            if b"Invalid job id" in err:
                return None   # Slurm knows no such job any more: it is over
        else:
            return UNREAD
        for line in out.decode("utf-8", "replace").splitlines():
            parts = line.strip().split("|")
            if len(parts) != 4:
                continue
            limit, cpus, nodes, mem = parts
            try:
                minutes = slurm.parse_time(limit)
            except slurm.PolicyError:
                return f"its time limit is {limit}"
            if minutes > self.limits.max_time:
                return f"its time limit became {limit}, over slurm.max_time"
            if cpus.isdigit() and int(cpus) > self.limits.max_cpus:
                return f"it got {cpus} CPUs, over slurm.max_cpus"
            if nodes.isdigit() and int(nodes) > 1:
                return f"it got {nodes} nodes"
            try:
                if slurm.parse_mem(mem) > self.limits.max_mem:
                    return f"its memory became {mem}, over slurm.max_mem"
            except slurm.PolicyError:
                pass  # a form walls does not read (per CPU, say): not judged
        return None

    def _limits(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        """``walls-limits``: what may be submitted from this box and how much is left.

        One ``key=value`` per line, ``format=1`` first (see `LIMITS_HELP`
        for the keys).  The limits are the box's snapshot.  The counts come
        from one ``squeue`` call and from ``submissions.json``, read
        without the lock; nothing is changed, and jobs that were given up
        are left out but not cancelled.  If the counts cannot be had, the
        other keys are still printed, with the refusal and its exit code.
        """
        if args == ["--help"]:
            return 0, LIMITS_HELP.encode(), b""
        if args:
            raise Refused("walls-limits takes no arguments ('walls-limits --help' says what it prints)",
                          kind="never")
        lim = self.limits
        keys: Dict[str, object] = {
            "format": 1,
            "max_jobs": lim.max_jobs,
            "user_max_jobs": lim.user_jobs,
            "max_submissions_per_day": lim.max_submissions_per_day,
            "user_max_submissions_per_day": lim.user_submissions_per_day,
            "max_tasks_per_submission": min(lim.max_array, lim.max_jobs, lim.user_jobs),
            "max_array": lim.max_array,
            "max_time_s": lim.max_time * 60,
            "default_time_s": lim.max_time * 60,
            "max_cpus": lim.max_cpus,
            "max_mem_mb": lim.max_mem,
            "default_mem_mb_per_cpu": DEFAULT_MEM_PER_CPU,
            "account": lim.account,
            "partitions": ",".join(lim.partitions),
        }
        problem: Optional[Refused] = None
        day = _today()
        try:
            usage = self._usage(self.live_jobs())
            day = max(day, self._read_counts()[0])
            keys.update({
                "live_jobs": usage.live,
                "user_live_jobs": usage.user_live,
                "jobs_left": max(0, min(lim.max_jobs - usage.live, lim.user_jobs - usage.user_live)),
                "submissions_today": usage.today,
                "user_submissions_today": usage.user_today,
                "submissions_left": max(0, min(lim.max_submissions_per_day - usage.today,
                                               lim.user_submissions_per_day - usage.user_today)),
            })
        except Refused as exc:
            problem = exc
        # the counts start again when the UTC day after the one on record begins
        ends = (datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
                + datetime.timedelta(days=1))
        keys["day_ends_s"] = max(0, int(-(-(ends.timestamp() - _now()) // 1)))
        keys["day_ends"] = ends.isoformat()
        out = "".join(f"{k}={_LIMITS_UNSAFE.sub('', str(keys[k]))}\n" for k in LIMITS_KEYS if k in keys).encode()
        if problem is not None:
            code, _out, err = refusal(problem, "walls-limits")
            return code, out, err
        return 0, out, b""

    def _job_log(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        if len(args) != 1 or not slurm.JOBID_RE.fullmatch(args[0]):
            raise Refused("usage: walls-job-log JOBID")
        base = args[0].split("_")[0]
        job_dir = self._job_dir(base)
        if job_dir is not None:
            self._check_folder("walls-job-log", args[0], job_dir, base)
            logs = sorted(p for p in job_dir.glob("wrapper-*.log")
                          if p.name == f"wrapper-{args[0]}.log" or
                          ("_" not in args[0] and p.name.startswith(f"wrapper-{base}_")))
            if not logs:
                return 0, b"", f"walls-job-log: job {args[0]} has written no log yet\n".encode()
            out = b""
            for p in logs:
                with open(p, "rb") as fh:  # a job can make its log as large as it likes
                    fh.seek(max(0, os.fstat(fh.fileno()).st_size - MAX_LOG))
                    data = fh.read(MAX_LOG)
                out += (f"== {p.name}\n".encode() if len(logs) > 1 else b"") + _sanitise(data)
            return 0, out[-MAX_LOG:], b""
        raise Refused(f"walls-job-log: job {args[0]} was not submitted from a walls box")


# --------------------------------------------------------------------------
# The ledger, seen from the host ('walls slurm ...')
# --------------------------------------------------------------------------

@dataclass
class LedgerJob:
    """One submission from a box, as recorded in the ledger."""

    number: int
    job_id: str
    name: str
    #: the directory in the box that sbatch was run in (what the box said, not a host path)
    submit_dir: str
    submitted: float  # seconds since the epoch
    path: Path
    #: the walled folder whose box submitted it ("" for a job of an older walls)
    box_folder: str = ""


def ledger_jobs(root: Optional[Path] = None) -> List[LedgerJob]:
    """The recorded submissions, oldest first.  Folders of failed submissions are left out."""
    jobs: List[LedgerJob] = []
    base = (root or ledger_root()) / "jobs"
    if not base.is_dir():
        return jobs
    for job_dir in base.iterdir():
        if not job_dir.name.isdigit():
            continue
        try:
            spec = json.loads((job_dir / "spec.json").read_text())
            try:
                job_id = (job_dir / "jobid").read_text().strip()
                stamp = (job_dir / "jobid").stat().st_mtime
            except OSError:
                state, job_id = claim_state(job_dir)  # not recorded, but started: the claim has the id
                if state != "started":
                    continue
                stamp = (job_dir / CLAIM).stat().st_mtime
        except (OSError, ValueError):
            continue
        jobs.append(LedgerJob(int(job_dir.name), job_id, str(spec.get("job_name", "")),
                              str(spec.get("submit_dir", "")), stamp, job_dir, str(spec.get("box_folder", ""))))
    return sorted(jobs, key=lambda j: j.number)


def prune(root: Path, live: set, days: int, now: Optional[float] = None,
          numbers: Optional[set] = None) -> int:
    """Remove the folders of old finished jobs and keep ``broker.log`` small.

    Parameters
    ----------
    root
        The ledger folder.
    live
        Ids of the user's pending and running jobs; their folders stay.
    days
        Folders of jobs submitted longer ago than this are removed.
    now
        The current time (for tests).
    numbers
        The ledger numbers in the comments of the user's pending and running
        jobs, or None if they are not known.

    Returns
    -------
    :
        The number of folders removed.

    The caller holds the ledger lock.  A folder with a job id is kept for
    *days* and while its job is live; without one, the id in a ``started``
    claim counts the same.  A folder of a submission that was given up
    (claim ``abandoned``, no job id) goes as soon as no live job carries its
    number; it stays while *numbers* is not known.  Any other folder
    without a job id is one whose submission failed or is under way; it
    goes once it is a day old.
    """
    now = time.time() if now is None else now
    removed = 0
    jobs = root / "jobs"
    for job_dir in (list(jobs.iterdir()) if jobs.is_dir() else []):
        if not job_dir.name.isdigit():
            continue
        state, claim_id = claim_state(job_dir)
        if numbers is not None and int(job_dir.name) in numbers and state == "abandoned":
            continue  # a job that was given up is still in the queue: it looks for this folder
        try:
            job_id: Optional[str] = (job_dir / "jobid").read_text().strip()
            age = now - (job_dir / "jobid").stat().st_mtime
            limit = days * 86400.0
        except OSError:
            try:
                if state == "started":
                    job_id, age, limit = claim_id, now - (job_dir / CLAIM).stat().st_mtime, days * 86400.0
                elif state == "abandoned":
                    if numbers is None:
                        continue
                    job_id, age, limit = None, 1.0, 0.0
                else:
                    job_id, age, limit = None, now - job_dir.stat().st_mtime, 86400.0
            except OSError:
                continue
        if age <= limit or (job_id is not None and job_id in live):
            continue
        shutil.rmtree(job_dir, ignore_errors=True)
        removed += not job_dir.exists()
    forget_env(root, live, numbers, now)
    log = root / "broker.log"
    try:
        if log.stat().st_size > MAX_BROKER_LOG:
            os.replace(log, root / "broker.log.1")
    except OSError:
        pass
    return removed


def forget_env(root: Path, live: set, numbers: Optional[set], now: Optional[float] = None) -> int:
    """Empty the variables files of jobs that are over, keeping the names.

    A job's ``env`` holds the variables its box had at submission, with
    their values, and the ledger keeps a job's folder for ``slurm.keep_days``.
    Once the job is over the values are of no use.  The names go to
    ``env.names``, and a job that finds that file does not start
    (`job_run`): it would run without its variables.

    The caller holds the ledger lock.  Only for a job whose id is on record
    for longer than `UNSETTLED_FOR` (a job just submitted may not be listed
    yet), that is not among *live*, and whose number no live job carries;
    not at all while *numbers* is not known.  Temporary files a crash left
    beside a job's files go as well.

    Returns
    -------
    :
        The number of files emptied.
    """
    if numbers is None:
        return 0
    now = time.time() if now is None else now
    done = 0
    jobs = root / "jobs"
    for job_dir in (list(jobs.iterdir()) if jobs.is_dir() else []):
        if not job_dir.name.isdigit() or (job_dir / ENV_NAMES).exists():
            continue
        try:
            job_id = (job_dir / "jobid").read_text().strip()
            if now - (job_dir / "jobid").stat().st_mtime < UNSETTLED_FOR:
                continue
            if not job_id or job_id in live or int(job_dir.name) in numbers:
                continue
            text = (job_dir / "env").read_text(encoding="utf-8", errors="surrogateescape")
            try:
                words = shlex.split(text)
                # "export NAME=value" each: the words come in pairs
                names = [w.split("=", 1)[0] for w in words[1::2]]
                names = [n for n in dict.fromkeys(names) if slurm._ENV_NAME_RE.fullmatch(n)]
            except ValueError:
                names = []
            _write_atomic(job_dir / ENV_NAMES, "".join(n + "\n" for n in names), 0o400)
            _write_atomic(job_dir / "env", "", 0o400)
            for left in job_dir.glob(".*.tmp"):
                left.unlink()
            done += 1
        except OSError:
            continue
    return done


def host_slurm(cfg: Config) -> Tuple[Dict[str, str], Callable[[List[str]], Tuple[int, bytes, bytes]]]:
    """The Slurm commands and a function that runs one, for use on the host."""
    def run(argv: List[str]) -> Tuple[int, bytes, bytes]:
        try:
            res = subprocess.run(argv, env=clean_env(), stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=COMMAND_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, b"", f"{exc}\n".encode()
        return res.returncode, res.stdout, res.stderr
    return resolve_tools(cfg), run


def mark_ours(live: Sequence[slurm.LiveJob], run: Callable[[List[str]], Tuple[int, bytes, bytes]],
              squeue: str, root: Path) -> Optional[List[slurm.LiveJob]]:
    """Say of each job with a walls comment whether it is of the ledger *root*.

    A job is of this ledger when its working folder, by real path, is the
    ledger's ``jobs/N`` for the number N in its comment: the broker submits
    every job with that folder.  The comment alone does not say it, since a
    second ``WALLS_HOME`` of the same user numbers its jobs from 1 as well.
    One ``squeue --json`` call for the jobs with such a comment; none when
    there is no such job.

    Returns
    -------
    :
        The jobs with ``ours`` set, or None if squeue failed, could not be
        read, or left out one of the jobs (it ended since it was listed).
    """
    ids = sorted({j.job_id for j in live if j.number is not None})
    if not ids:
        return list(live)
    code, out, _ = run([squeue, "--json", "--jobs=" + ",".join(ids)])
    if code != 0:
        return None
    try:
        where = slurm.parse_workdirs(out.decode("utf-8", "replace"))
    except slurm.PolicyError:
        return None
    if any(i not in where for i in ids):
        return None
    jobs_dir = os.path.join(os.path.realpath(root), "jobs")
    return [j if j.number is None else
            dataclasses.replace(j, ours=os.path.realpath(where[j.job_id]) == os.path.join(jobs_dir, str(j.number)))
            for j in live]


def host_live_jobs(tools: Dict[str, str], run: Callable[[List[str]], Tuple[int, bytes, bytes]],
                   root: Optional[Path] = None) -> Optional[List[slurm.LiveJob]]:
    """The user's pending and running jobs, or None if squeue could not be asked or read.

    Each job with a walls comment says whether it is of the ledger *root*
    (default: `ledger_root`), see `mark_ours`.
    """
    for _attempt in range(2):
        code, out, _ = run([tools["squeue"], "--me", "--noheader", "--array", f"--format={slurm.JOBS_FORMAT}"])
        if code != 0:
            return None
        try:
            live = slurm.parse_jobs(out.decode("utf-8", "replace"))
        except slurm.PolicyError:
            return None
        marked = mark_ours(live, run, tools["squeue"], root or ledger_root())
        if marked is not None:
            return marked
    return None


def job_states(jobs: Sequence[LedgerJob], tools: Dict[str, str],
               run: Callable[[List[str]], Tuple[int, bytes, bytes]]) -> Tuple[Dict[str, str], Optional[set]]:
    """Look up the states of ledger jobs in Slurm.

    Returns
    -------
    :
        ``(states, live)``: a state per job id (for an array, its tasks'
        states joined), and the ids of all the user's pending and running
        jobs, or None if squeue could not be asked.
    """
    states: Dict[str, List[str]] = {}
    live: Optional[set] = None
    listed = host_live_jobs(tools, run)
    if listed is not None:
        live = {j.job_id for j in listed}
        for j in listed:
            states.setdefault(j.job_id, []).append(j.state)
    rest = [j.job_id for j in jobs if j.job_id not in states]
    if rest:
        code, out, _ = run([tools["sacct"], "--noheader", "--parsable2", "--allocations",
                            f"--user={getpass.getuser()}", "--jobs=" + ",".join(rest), "--format=jobid,state"])
        if code == 0:
            for line in out.decode("utf-8", "replace").splitlines():
                job, _, state = line.partition("|")
                if state:
                    states.setdefault(job.split("_")[0], []).append(state.split()[0])
    return {k: ",".join(sorted(set(v))) for k, v in states.items()}, live


def doctor_check(cfg: Config, launch: Launch, apptainer: Optional[str]) -> Tuple[Optional[bool], str]:
    """One line for ``walls doctor``: whether Slurm access works for this folder.

    Parameters
    ----------
    cfg
        The effective configuration.
    launch
        A launch for the folder (its mounts and image are looked at).
    apptainer
        Path of the container runtime, or None if it was not found (the
        image is then not checked for perl).
    """
    if not cfg["slurm"]["enabled"]:
        return True, "Slurm access: off for this folder (turn it on with 'walls run --slurm' or slurm.enabled)"
    try:
        tools = resolve_tools(cfg)
        check_safe(launch, tools, os.path.realpath(apptainer) if apptainer else "", cfg)
    except LaunchError as exc:
        return False, f"Slurm access: {exc}"
    if apptainer and launch.image.exists() and not image_has_perl(apptainer, launch.image):
        return False, (f"Slurm access: the image {launch.image} has no perl with the module "
                       "IO::Socket::UNIX, which the Slurm commands in a box need")
    try:
        caps = C.user_caps(C.load_raw())
    except C.ConfigError as exc:
        return False, f"Slurm access: {exc}"
    lim = slurm.Limits.from_config(cfg["slurm"], {k: v[0] for k, v in caps.items()})
    return (True if lim.account else None), (
        f"Slurm access: on; from this folder at most {lim.max_jobs} job(s) at a time and "
        f"{lim.max_submissions_per_day} submissions a day, each up to {slurm.format_time(lim.max_time)}, "
        f"{lim.max_cpus} CPU(s), {slurm.format_mem(lim.max_mem)}; from all folders together at most "
        f"{lim.user_jobs} job(s) at a time ({caps['user_max_jobs'][1]}) and {lim.user_submissions_per_day} "
        f"submissions a day ({caps['user_max_submissions_per_day'][1]}); "
        + (f"account {lim.account}" if lim.account else "no account set (slurm.account): jobs go to your default account"))


# --------------------------------------------------------------------------
# Protocol
# --------------------------------------------------------------------------

def printable(text: str, keep_newlines: bool = False) -> str:
    """*text* with everything a terminal could act on replaced by ``?``.

    What a box sends ends up in the log and in what ``walls slurm`` prints on
    the host; escape sequences and line breaks in it could hide or forge
    lines there.
    """
    return "".join(c if c.isprintable() or (keep_newlines and c == "\n") else "?" for c in text)


def _sanitise(data: bytes) -> bytes:
    """Drop control characters (terminal escapes) from a log, keeping tabs and newlines."""
    return bytes(b for b in data if b in (9, 10) or 32 <= b != 127)


def _b64(line: bytes) -> str:
    try:
        return base64.b64decode(line, validate=True).decode("utf-8", "surrogateescape")
    except ValueError as exc:
        raise Refused("malformed request", kind="never") from exc


class _RequestReader:
    """Reads the lines of one request from a connection, under one deadline.

    A time limit per read is not enough: a client that sends a byte now and
    then would hold one of the few connections for as long as it likes.
    Only the time spent waiting for the client counts, not the time the
    broker takes itself (the rate limit, the lock, ``--wait``).
    """

    def __init__(self, conn: socket.socket, seconds: float) -> None:
        self.conn = conn
        self.left = seconds
        self.buf = bytearray()

    def readline(self, limit: int) -> bytes:
        """Return one line with its newline, or at most *limit* bytes, or what came before the end."""
        while True:
            at = self.buf.find(b"\n")
            if at >= 0 or len(self.buf) >= limit:
                break
            if self.left <= 0:
                raise socket.timeout("the request took too long")
            self.conn.settimeout(min(READ_TIMEOUT, self.left))
            began = time.monotonic()
            try:
                data = self.conn.recv(65536)
            finally:
                self.left -= time.monotonic() - began
                self.conn.settimeout(READ_TIMEOUT)   # for what is sent, and for whoever reads next
            if not data:
                break
            self.buf += data
        cut = min(at + 1 if at >= 0 else len(self.buf), limit)
        line = bytes(self.buf[:cut])
        del self.buf[:cut]
        return line


def _read_request(fh) -> Tuple[str, str, List[str], List[Tuple[str, str]]]:
    """Read a request: command name, working directory, arguments, environment."""
    total = 0
    cmd = cwd = None
    args: List[str] = []
    env: List[Tuple[str, str]] = []
    first = True
    while True:
        line = fh.readline(MAX_REQUEST + 1)
        total += len(line)
        if not line.endswith(b"\n") or total > MAX_REQUEST:
            raise Refused("request too large or cut short")
        line = line[:-1]
        if first:
            if line != b"walls-slurm 1":
                raise Refused("unknown protocol")
            first = False
            continue
        if line == b"end":
            break
        key, _, value = line.partition(b" ")
        text = _b64(value)
        if key == b"cmd":
            cmd = text
        elif key == b"cwd":
            cwd = text
        elif key == b"arg":
            if len(args) >= MAX_ARGS:
                raise Refused("too many arguments")
            args.append(text)
        elif key == b"env":
            name, eq, val = text.partition("=")
            if eq:
                env.append((name, val))
        else:
            raise Refused("malformed request")
    if not cmd or cwd is None:
        raise Refused("malformed request")
    return cmd, cwd, args, env


def _read_script(fh) -> str:
    """Read the script the box sends after being asked for it."""
    line = fh.readline(2 * slurm.MAX_SCRIPT)
    if not line.endswith(b"\n"):
        raise Refused("sbatch: error: Batch script is too large", kind="never")
    key, _, value = line[:-1].partition(b" ")
    if key == b"noscript":
        raise NoScript("the box could not open the script file", kind="never")
    if key != b"script":
        raise Refused("malformed request", kind="never")
    return _b64(value)


def _chunks(out: bytes, err: bytes) -> List[bytes]:
    """Output for the box, as lines of the protocol."""
    chunks = []
    for tag, data in ((b"o ", out), (b"e ", err)):
        for k in range(0, len(data), 32768):
            chunks.append(tag + base64.b64encode(data[k:k + 32768]) + b"\n")
    return chunks


def _reply(conn: socket.socket, code: int, out: bytes, err: bytes) -> bool:
    """Send the answer to a request; False if the box is no longer there to take it."""
    chunks = _chunks(out, err)
    chunks.append(f"x {code & 255}\n".encode())
    try:
        conn.sendall(b"".join(chunks))
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# Running a job (on the compute node, outside the box it starts)
# --------------------------------------------------------------------------

#: Runs in the job's box.  The job's output files are opened before anything
#: of the box (its bashrc, the job's environment) is read, so that nothing in
#: the box holds the descriptors the job started with: those are Slurm's log
#: for the wrapper, a file outside the box.
_JOB_SHELL = r'''
. /walls/job/vars
cd "$WALLS_CWD" || { echo "walls: cannot change to $WALLS_CWD" >&2; exit 1; }
exec 3>&2
if [ "$WALLS_APPEND" = 1 ]; then exec >>"$WALLS_OUT"; else exec >"$WALLS_OUT"; fi || exit 1
if [ "$WALLS_ERR" = "$WALLS_OUT" ]; then exec 2>&1
elif [ "$WALLS_APPEND" = 1 ]; then exec 2>>"$WALLS_ERR"; else exec 2>"$WALLS_ERR"; fi \
    || { echo "walls: cannot open $WALLS_ERR" >&3; exit 1; }
exec 3>&- <"$WALLS_IN" || exit 1
. /walls/bashrc
. /walls/job/env
. /walls/job/vars
unset WALLS_CWD WALLS_OUT WALLS_ERR WALLS_IN WALLS_APPEND
exec "$@"
'''


def _job_folder(spec_dir: str) -> str:
    """The real path of *spec_dir*, which must be a job folder in the ledger.

    Raises
    ------
    LaunchError
        If it is not.
    """
    spec_path = os.path.realpath(spec_dir)
    if not _is_within(spec_path, str(ledger_root() / "jobs")) or spec_path == str(ledger_root() / "jobs"):
        raise LaunchError(f"{spec_dir} is not a job folder of walls")
    return spec_path


def may_start(spec_dir: str, environ: Dict[str, str]) -> bool:
    """Whether the job in *environ* may run the script of the job folder *spec_dir*.

    It may if it gets the claim ``started <job id>`` in, or finds exactly
    that (another task of the same array, or the job starting again).
    Anything else means no: the broker gave the submission up, or the claim
    or the folder cannot be read.  The folder is never created here.

    Raises
    ------
    LaunchError
        If *spec_dir* is not a job folder in the ledger.
    """
    job_dir = Path(_job_folder(spec_dir))
    job_id = environ.get("SLURM_ARRAY_JOB_ID") or environ.get("SLURM_JOB_ID") or ""
    if not re.fullmatch(r"\d{1,18}", job_id):
        return False
    try:
        return create_claim(job_dir, f"started {job_id}") or claim_state(job_dir) == ("started", job_id)
    except OSError:
        return False


#: What a job prints when it is started a second time.
STARTED_BEFORE = ("walls: this job (or this task of the array) has started before and was started "
                  "again by Slurm. A second run is not counted against the limits, so it is not "
                  "made. Submit the job again.")


def started_before(spec_dir: str, environ: Dict[str, str]) -> bool:
    """Whether this job, or this task of its array, has been started already.

    The claim (`may_start`) is one file for all tasks of an array, and a job
    that starts again finds its own claim and may run.  So each start also
    leaves a marker of its own, ``started.<task>``, made so that only the
    first start can make it.  A start that finds the marker is a second run
    of the same job (Slurm requeued it): it must not run.  A job that was
    requeued before it ever started, after a failed prolog for one, has left
    no marker and runs.

    A marker that cannot be made counts as "started before": a job is not
    run when this cannot be told.
    """
    task = environ.get("SLURM_ARRAY_TASK_ID") or ""
    name = "started." + (task if re.fullmatch(r"\d{1,18}", task) else "job")
    try:
        fd = os.open(os.path.join(_job_folder(spec_dir), name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        return True
    os.close(fd)
    return False


def recheck_mounts(argv: List[str], path_mounts: Optional[Sequence[str]],
                   log: Callable[[str], None]) -> List[str]:
    """Look again at every folder a job's stored command mounts.

    The command was checked when the box that submitted the job started.
    The job starts hours later, and a box can have changed its folder
    meanwhile: every folder mounted from the host must still be a folder
    and its own real path.

    Parameters
    ----------
    argv
        The stored Apptainer command, up to the image.
    path_mounts
        The mounts that come from the host ``PATH`` (None for a job stored
        by a version that did not say: all are then taken as asked for).
    log
        Called with a line for each mount that is left out.

    Returns
    -------
    :
        The command, without the ``PATH`` mounts that have changed.

    Raises
    ------
    LaunchError
        If the walled folder or a mount the user asked for has changed, a
        stored mount cannot be read, or the image is no longer a file of
        its own outside every place a box can write.
    """
    home = os.path.realpath(walls_home())
    optional = set(path_mounts or ())
    out: List[str] = []
    skip = False
    for i, arg in enumerate(argv):
        if skip:
            skip = False
            continue
        if arg != "--bind" or i + 1 >= len(argv):
            out.append(arg)
            continue
        value = argv[i + 1]
        parts = value.split(":")
        if len(parts) not in (2, 3) or not parts[0].startswith("/") or "," in value or "\\" in value:
            raise LaunchError(f"the job's stored mount {walled.printable(value)} cannot be read; "
                              "the job does not start")
        source = parts[0]
        skip = True
        if parts[1] in (INFO_IN_BOX, CLAUDE_IN_BOX) and not (os.path.realpath(source) == source
                                                              and os.path.isdir(source)):
            # walls' own, in WALLS_HOME, made when the submitting box started
            raise LaunchError(
                f"{walled.printable(source)}, which holds what the job's box is told about itself, is "
                "gone or a link (the folder 'info' in WALLS_HOME was cleared or changed after the job "
                "was submitted). The job does not start; submit it again from a box started now.")
        if _is_within(source, home) or parts[1] == RCFILE_IN_BOX:
            # walls' own files: the box cannot reach WALLS_HOME, and the
            # rcfile is replaced by the job's own copy in the ledger
            out += [arg, value]
            continue
        if os.path.realpath(source) == source and os.path.isdir(source):
            out += [arg, value]
        elif source in optional:
            log(f"walls: the PATH folder {walled.printable(source)} has changed since the job was "
                "submitted (it is a link now, or gone) and is not mounted in this job")
        else:
            raise LaunchError(
                f"{walled.printable(source)} was a folder when the job was submitted and is now a link "
                "or gone. walls does not mount where a link leads; the job does not start.")
    image = out[-1]
    places = [e.path for e in walled.entries()]
    inside = next((p for form in walled.steps(image) for p in places if _is_within(form, p)), None)
    if inside or os.path.realpath(image) != image or not os.path.isfile(image):
        where = f" (it is in {inside}, which a box can write)" if inside else ""
        raise LaunchError(f"the image {walled.printable(image)} is no longer a file of its own outside "
                          f"what boxes can write{where}; the job does not start")
    return out


def job_argv(spec_dir: str, environ: Dict[str, str]) -> Tuple[List[str], str, str]:
    """Build the command that runs a submitted job in a box.

    Only ``spec.json`` in *spec_dir* (written by the broker) and the job's
    own Slurm variables are read: no configuration, no ``PATH``, nothing
    from the walled folder.

    Parameters
    ----------
    spec_dir
        The job's folder in the ledger.
    environ
        The environment Slurm gave the job.

    Returns
    -------
    :
        ``(argv, vars path, vars text)``: the Apptainer command, and a file
        to write before running it (the job's variables, sourced in the box).

    Raises
    ------
    LaunchError
        If the folder is not a job folder in the ledger or the spec is of
        an unknown version.
    """
    spec_path = _job_folder(spec_dir)
    with open(os.path.join(spec_path, "spec.json")) as fh:
        spec = json.load(fh)
    if spec.get("version") != 1:
        raise LaunchError(f"{spec_path}/spec.json was written by another version of walls")
    argv = recheck_mounts(list(spec["argv"]), spec.get("path_mounts"),
                          lambda line: print(line, file=sys.stderr))
    image = argv.pop()
    tmp = os.path.realpath(environ.get("TMPDIR") or "/tmp")
    # Names nobody can make first: with a TMPDIR shared between jobs and users
    # (plain /tmp) a fixed name could be another user's folder or link.
    # `job_run` creates both, and fails if either is there already.
    fresh = secrets.token_hex(8)
    work = os.path.join(tmp, f"walls-work-{fresh}")
    argv[argv.index("--workdir") + 1] = work
    argv = [os.path.join(spec_path, "rcfile") + f":{RCFILE_IN_BOX}:ro" if a.endswith(f":{RCFILE_IN_BOX}:ro") else a
            for a in argv]
    if "--pid" not in argv:
        argv += ["--pid", "--ipc"]

    job_id = environ.get("SLURM_JOB_ID", "0")
    names = dict(
        job_id=job_id,
        array_job_id=environ.get("SLURM_ARRAY_JOB_ID"),
        array_task_id=environ.get("SLURM_ARRAY_TASK_ID"),
        job_name=spec["job_name"],
        user=environ.get("USER") or getpass.getuser(),
        node=(environ.get("SLURMD_NODENAME") or socket.gethostname()).split(".")[0],
    )
    variables = {k: v for k, v in sorted(environ.items()) if _SLURM_PASS_RE.fullmatch(k)}
    variables.update({
        "SLURM_SUBMIT_DIR": spec["submit_dir"],
        "SLURM_JOB_NAME": spec["job_name"],
        "TMPDIR": "/tmp",
        "WALLS_CWD": spec["cwd"],
        "WALLS_OUT": slurm.expand_pattern(spec["output"], **names),
        "WALLS_ERR": slurm.expand_pattern(spec["error"], **names),
        "WALLS_IN": slurm.expand_pattern(spec["input"], **names),
        "WALLS_APPEND": "1" if spec["append"] else "0",
    })
    vars_path = os.path.join(tmp, f"walls-job-vars-{fresh}")
    argv += [
        "--bind", os.path.join(spec_path, "script") + f":{JOB_SCRIPT_IN_BOX}:ro",
        "--bind", os.path.join(spec_path, "env") + f":{JOB_ENV_IN_BOX}:ro",
        "--bind", f"{vars_path}:{JOB_VARS_IN_BOX}:ro",
        image, "bash", "-c", _JOB_SHELL, "walls", JOB_SCRIPT_IN_BOX, *spec["args"],
    ]
    return argv, vars_path, slurm.render_env_file(variables.items())


def job_run(spec_dir: str) -> None:
    """Run a submitted job: start its box and replace this process with it.

    The job's claim is settled first (see `may_start`).  A job that may not
    run exits with 1, not 0: a job that did nothing must not count as done
    for a job that waits for it (``--dependency=afterok``).
    """
    environ = dict(os.environ)
    if os.path.exists(os.path.join(spec_dir, ENV_NAMES)):
        # the job was over, its variables are gone: started again by hand
        print(ENV_FORGOTTEN, file=sys.stderr)
        sys.exit(1)
    if not may_start(spec_dir, environ):
        print(GIVEN_UP, file=sys.stderr)
        sys.exit(1)
    if started_before(spec_dir, environ):
        print(STARTED_BEFORE, file=sys.stderr)
        sys.exit(1)
    if not os.path.isdir(environ.get("TMPDIR") or ""):
        # no folder of the job's own: make one, so that no fixed name in /tmp is used
        environ["TMPDIR"] = tempfile.mkdtemp(prefix="walls-job-")
    argv, vars_path, vars_text = job_argv(spec_dir, environ)
    with open(os.path.join(os.path.realpath(spec_dir), "spec.json")) as fh:
        spec = json.load(fh)
    scaffold = spec.get("scaffold")
    if scaffold:
        os.makedirs(scaffold, exist_ok=True)
    os.mkdir(argv[argv.index("--workdir") + 1], 0o700)   # new: see `job_argv`
    fd = os.open(vars_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(vars_text)
    if not fresh_session_keyring():
        # A spec without the key was written by a version that did not ask: not allowed.
        if spec.get("allow_shared_keyring") is not True:
            print("walls: could not give the job's box a session keyring of its own on this node, so the "
                  "job is not run: its box could read the keys of the job's session. To run such jobs "
                  "anyway, set launch.allow_shared_keyring before starting the box that submits.",
                  file=sys.stderr)
            sys.exit(1)
        print("walls: warning: could not give the job's box its own session keyring", file=sys.stderr)
    sys.stdout.flush()
    # The environment is built here too: on a compute node a site's job
    # prolog, or the job's own exported variables, could set APPTAINER_BIND.
    os.execve(argv[0], argv, hostenv.build("box", environ=environ))


# --------------------------------------------------------------------------
# Setting up Slurm access for a box
# --------------------------------------------------------------------------

@dataclass
class Session:
    """A box with Slurm access, ready to start: its launch and its broker."""

    launch: Launch
    broker: Optional[Broker]
    warnings: List[str]


def open_session(build: Callable[..., Launch], cfg: Config, dry_run: bool = False,
                 raw: Optional[Config] = None) -> Session:
    """Prepare a box with Slurm access.

    Parameters
    ----------
    build
        Builds a `Launch` for the box; called as ``build(**kw)`` with the
        keyword arguments ``slurm_bin``, ``slurm_run``, ``pass_env``,
        ``command``, ``aliases``, ``host_prompt``, ``apptainer`` and
        ``private_pid`` that this function adds (see
        `walls.launch.build_command`).
    cfg
        The effective configuration.
    dry_run
        If True, nothing is created or checked against the host: the launch
        shows where things would be mounted and there is no broker.
    raw
        The whole configuration as read from the file, from which the limits
        for all boxes together are worked out (`walls.config.user_caps`).
        If None, it is read here.

    Returns
    -------
    :
        The launch for the box, the broker to run beside it (None for a dry
        run) and warnings to show.

    Raises
    ------
    LaunchError
        If Slurm access cannot be given safely (see `check_safe`), a Slurm
        command is missing, or the image lacks perl.
    """
    caps = C.user_caps(C.load_raw() if raw is None else raw)
    limits = slurm.Limits.from_config(cfg["slurm"], {k: v[0] for k, v in caps.items()})
    warnings: List[str] = []
    if not limits.account:
        warnings.append("Slurm access is on with no account set (slurm.account): jobs go to your "
                        "default account")
    allow_shared = bool(cfg["slurm"].get("allow_shared_pid", False))
    if not cfg["apptainer"]["private_pid"]:
        if not allow_shared:
            raise LaunchError(SHARED_PID_REFUSAL)
        warnings.append("Slurm access in a box that shares the host's processes "
                        "(slurm.allow_shared_pid is on): the box can signal the programs walls runs "
                        "for it, such as the squeue that checks a job against the limits")
    elif dry_run and not allow_shared:
        warnings.append("dry run: at a real start walls first measures that the box gets a process "
                        "namespace of its own, and gives no Slurm access without one")
    if dry_run:
        launch = build(slurm_bin="<run folder>/bin", slurm_run="<run folder>/run")
        warnings.append("dry run: a Slurm broker would run beside this box")
        return Session(launch, None, warnings)

    tools = resolve_tools(cfg)
    probe = build(aliases=[], host_prompt="")  # only its mounts and image are looked at
    apptainer = shutil.which(probe.argv[0]) or probe.argv[0]
    apptainer = os.path.realpath(apptainer)
    check_safe(probe, tools, apptainer, cfg)
    if not os.path.isfile(probe.image):
        raise LaunchError(f"image not found: {probe.image}. Run 'walls image pull', or 'walls doctor'.")
    if cfg["apptainer"]["private_pid"] and not allow_shared:
        private, said = pid_namespace_is_private(apptainer, probe.image, cfg["apptainer"].get("extra_args", []),
                                                 env=probe.env())
        if not private:
            raise LaunchError(
                "Slurm access is on (slurm.enabled), but walls could not see that a box on this host "
                f"gets a process namespace of its own ({said}). " + SHARED_PID_REFUSAL)
    if not image_has_perl(apptainer, probe.image, env=probe.env()):
        raise LaunchError(
            f"Slurm access is on (slurm.enabled), but the image {probe.image} has no perl with the "
            "module IO::Socket::UNIX, which the Slurm commands in a box need. "
            "Use an image that has it, or 'walls run --no-slurm'.")
    _root, _wrapper, stubs = ensure_ledger()
    job = build(slurm_bin=str(stubs), pass_env=False, command=(), aliases=[], host_prompt="",
                apptainer=apptainer, private_pid=True, relay=False,   # a job's box gets no relay
                job=True)
    check_safe(job, tools, apptainer, cfg)      # what a job is started from is what was checked
    if not dry_run:
        # what a job's box is told about itself: mounted from WALLS_HOME when the job starts
        write_info(job)
    template = JobTemplate(argv=job.box_argv, rcfile_text=job.rcfile_text, scaffold=job.scaffold,
                           path_mounts=list(job.path_mounts), allow_shared_keyring=job.allow_shared_keyring)
    run_dir = make_run_dir([str(probe.cwd), *probe.mounts], cfg)
    try:
        launch = build(slurm_bin=str(run_dir / "bin"), slurm_run=str(run_dir / "run"))
        check_safe(launch, tools, apptainer, cfg)   # and so is the box itself
        relayed = cfg["apptainer"].get("network", "host") == "relay"
        not_for_jobs: Optional[Dict[str, str]] = None
        if relayed:
            from . import ghread
            from . import relay as R

            # the relay's proxy and, with read-only GitHub, its CA bundle, the dummy token and the
            # rewriting of SSH remotes: a job's box has no relay, so none of it would work there
            not_for_jobs = dict(R.BOX_ENV)
            if ghread.enabled(cfg):
                not_for_jobs.update(ghread.box_env(R.RUN_IN_BOX))
        broker = Broker(limits, tools, template, run_dir, box_folder=C.folder_key(probe.cwd),
                        not_for_jobs=not_for_jobs)
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise
    return Session(launch, broker, warnings)
