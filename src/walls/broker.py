"""The Slurm broker: runs outside a box and submits jobs on its behalf.

A box cannot reach Slurm itself (it has neither the commands nor the munge
socket).  When ``slurm.enabled`` is set, walls stays alive as the parent of
the box and runs a broker in it.  Small commands in the box (``sbatch``,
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
import datetime
import fcntl
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from . import shim, slurm
from .config import Config, cache_dir, walls_home
from .launch import Launch, LaunchError, RCFILE_IN_BOX, fresh_session_keyring
from .shellenv import _is_within

#: Where the broker's socket folder and the commands appear in a box.
RUN_IN_BOX = "/walls/slurm/run"
BIN_IN_BOX = "/walls/slurm/bin"
#: Where a job's script and environment files appear in the job's box.
JOB_SCRIPT_IN_BOX = "/walls/job/script"
JOB_ENV_IN_BOX = "/walls/job/env"
JOB_VARS_IN_BOX = "/walls/job/vars"

#: The Slurm commands the broker runs.
TOOLS = ("sbatch", "squeue", "scancel", "sacct", "sinfo")

#: Limits on what one connection may send.
MAX_REQUEST = 8 * 1024 * 1024
MAX_ARGS = 4096
MAX_CONNECTIONS = 8
READ_TIMEOUT = 60.0
#: Longest a Slurm command may take before the broker gives up on it.
COMMAND_TIMEOUT = 120.0
#: Largest part of a job's wrapper log that ``walls-job-log`` returns.
MAX_LOG = 256 * 1024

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
                "to start a box without Slurm access, use 'walls --no-slurm'.")
        tools[name] = os.path.realpath(path)
    return tools


def package_parent() -> str:
    """The folder that contains the ``walls`` package (real path)."""
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def check_safe(launch: Launch, tools: Dict[str, str], apptainer: str) -> None:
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
    trusted = {
        "the Python that runs walls": os.path.realpath(sys.executable),
        "the walls package": package_parent(),
        "Apptainer": apptainer,
        "the image": os.path.realpath(launch.image),
    }
    trusted.update({f"the Slurm command {k}": v for k, v in tools.items()})
    for what, path in trusted.items():
        for w in writable:
            if _is_within(path, w):
                raise LaunchError(
                    f"Slurm access is on (slurm.enabled), but {what} ({path}) is inside {w}, which the "
                    "box can write to. A job submitted from the box runs that program outside any box, "
                    "so this would let the box out. Start the box without Slurm access "
                    "('walls --no-slurm'), or use a walls that is installed outside this folder.")
    for m in launch.mounts:
        if _is_within("/run/munge", m) or _is_within(m, "/run/munge"):
            raise LaunchError(
                f"Slurm access is on (slurm.enabled), but the mount {m} would put the munge socket in "
                "the box, which gives the box Slurm access without any limit. Remove the mount or use "
                "'walls --no-slurm'.")
    root = str(ledger_root())
    if not _SAFE_PATH_RE.match(root):
        raise LaunchError(
            f"Slurm access is on (slurm.enabled), but the path of the walls folder ({root}) has "
            "characters other than letters, digits and . _ / + -. It is passed to sbatch, and some "
            "sites hand it to a shell. Set WALLS_HOME to a plainer path or use 'walls --no-slurm'.")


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
        f"exec {shlex.quote(os.path.realpath(sys.executable))} -I -c {shlex.quote(code)} "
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
    for name in (*TOOLS, "srun", "salloc", "scontrol"):
        if not (stubs / name).exists():
            _write_atomic(stubs / name, _STUB, 0o755)
    return root, wrapper, stubs


def _write_atomic(path: Path, text: str, mode: int) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def make_run_dir() -> Path:
    """Create the private folder (node-local) for the socket and the commands."""
    base = os.environ.get("TMPDIR") or "/tmp"
    if not os.path.isdir(base) or len(base) > 60:
        base = "/tmp"
    run = Path(tempfile.mkdtemp(prefix="walls-slurm-", dir=base))
    (run / "run").mkdir()
    (run / "bin").mkdir()
    shim.install(run / "bin")
    return run


def image_has_perl(apptainer: str, image: os.PathLike, timeout: float = 120.0) -> bool:
    """Whether *image* has perl with the modules the Slurm commands need.

    The answer is remembered per image file (path, size and modification
    time) in the walls cache.
    """
    real = os.path.realpath(str(image))
    try:
        st = os.stat(real)
    except OSError:
        return False
    key = f"{real}|{st.st_size}|{st.st_mtime_ns}"
    cache_file = cache_dir() / "image-perl.json"
    try:
        cache = json.loads(cache_file.read_text())
    except (OSError, ValueError):
        cache = {}
    if key not in cache:
        cmd = [apptainer, "exec", "--userns", "--contain", "--cleanenv", real, "perl", *shim.PERL_MODULES, "-e1"]
        try:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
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
           "LANG": "C.UTF-8"}
    if os.environ.get("TZ"):
        env["TZ"] = os.environ["TZ"]
    return env


# --------------------------------------------------------------------------
# The broker
# --------------------------------------------------------------------------

class Refused(Exception):
    """A request the broker does not carry out; the text goes to the box."""


@dataclass
class JobTemplate:
    """What a job needs to start a box like the one that submitted it."""

    #: Apptainer command up to and including the image, without Slurm access.
    argv: List[str]
    rcfile_text: str
    #: Empty folder tree that must exist before the box starts (or None).
    scaffold: Optional[str]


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
    ) -> None:
        self.limits = limits
        self.tools = tools
        self.template = template
        self.run_dir = run_dir
        self.user = getpass.getuser()
        self.root, self.wrapper, self.stubs = ensure_ledger()
        self._run = runner or self._run_command
        self._rate, self._burst = rate, float(burst)
        self._tokens, self._stamp = float(burst), time.monotonic()
        self._bucket_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._sock: Optional[socket.socket] = None
        self._closed = False

    # --- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Bind the socket and start serving in a background thread."""
        path = str(self.run_dir / "run" / "sock")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        os.chmod(path, 0o600)
        sock.listen(16)
        self._sock = sock
        threading.Thread(target=self._accept, name="walls-broker", daemon=True).start()

    def close(self) -> None:
        """Stop serving and remove the run folder."""
        self._closed = True
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def run_box(self, argv: Sequence[str]) -> int:
        """Run the box as a child, serve it until it ends, and return its exit code.

        The terminal sends an interrupt to the box and to walls alike; walls
        ignores it.  A request to terminate or a hang-up is passed on to the
        box.
        """
        proc = subprocess.Popen(list(argv))

        def forward(signum: int, _frame: object) -> None:
            try:
                proc.send_signal(signum)
            except OSError:
                pass

        # Handlers, not SIG_IGN: an ignored signal would stay ignored in the box.
        old = {s: signal.signal(s, (lambda *_: None) if s in (signal.SIGINT, signal.SIGQUIT) else forward)
               for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)}
        try:
            rc = proc.wait()
        finally:
            for s, h in old.items():
                signal.signal(s, h)
            self.close()
        return rc if rc >= 0 else 128 - rc

    # --- plumbing ----------------------------------------------------------

    def _accept(self) -> None:
        assert self._sock is not None
        while not self._closed:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            if not self._slots.acquire(blocking=False):
                _reply(conn, 1, b"", b"walls: too many Slurm requests at once; try again\n")
                conn.close()
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(READ_TIMEOUT)
            fh = conn.makefile("rb")
            try:
                cmd, cwd, args, env = _read_request(fh)
            except Refused as exc:
                _reply(conn, 1, b"", f"walls: {exc}\n".encode())
                return

            def ask_script(question: str) -> str:
                conn.sendall(question.encode() + b"\n")
                return _read_script(fh)

            self._throttle()
            try:
                code, out, err = self.handle(cmd, cwd, args, env, ask_script)
            except (Refused, slurm.PolicyError) as exc:
                code, out, err = 1, b"", (str(exc).rstrip("\n") + "\n").encode()
            except Exception as exc:  # never let a request take the broker down
                code, out, err = 1, b"", f"walls: internal error in the Slurm broker: {exc!r}\n".encode()
            self._log(cmd, args, code, err)
            _reply(conn, code, out, err)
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

    def _run_command(self, argv: List[str]) -> Tuple[int, bytes, bytes]:
        try:
            res = subprocess.run(argv, env=clean_env(), cwd=str(self.root), stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            return 1, b"", f"walls: {os.path.basename(argv[0])} did not answer in time\n".encode()
        return res.returncode, res.stdout, res.stderr

    def _log(self, cmd: str, args: List[str], code: int, err: bytes) -> None:
        entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "cmd": cmd,
                 "args": args, "exit": code}
        if code:
            entry["message"] = err.decode("utf-8", "replace")[:500]
        try:
            with open(self.root / "broker.log", "a") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the per-user lock: counting, submitting and recording are one step."""
        with open(self.root / "lock", "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    # --- requests ----------------------------------------------------------

    def handle(self, cmd: str, cwd: str, args: List[str], env: List[Tuple[str, str]],
               ask_script: Callable[[str], str]) -> Tuple[int, bytes, bytes]:
        """Carry out one request and return ``(exit code, stdout, stderr)``."""
        if cmd in ("squeue", "sacct", "sinfo"):
            return self._run([self.tools[cmd], *slurm.plan_query(cmd, args, self.user)])
        if cmd == "scancel":
            return self._scancel(args)
        if cmd == "sbatch":
            return self._sbatch(cwd, args, env, ask_script)
        if cmd == "walls-job-log":
            return self._job_log(args)
        raise Refused(f"walls: {cmd} is not available in a box")

    def live_jobs(self) -> List[slurm.LiveJob]:
        """The user's unfinished jobs, from Slurm.

        Raises
        ------
        Refused
            If squeue fails or its output cannot be read.  Submitting is
            then refused: the job limit rests on this count.
        """
        code, out, err = self._run([self.tools["squeue"], "--me", "--noheader", "--array",
                                    f"--format={slurm.JOBS_FORMAT}"])
        if code != 0:
            raise Refused("walls: could not list your jobs, so nothing was submitted or cancelled: "
                          + err.decode("utf-8", "replace").strip())
        try:
            return slurm.parse_jobs(out.decode("utf-8", "replace"))
        except slurm.PolicyError as exc:
            raise Refused(f"walls: could not read the list of your jobs ({exc}); nothing was done") from exc

    def _scancel(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        options, ids = slurm.plan_scancel(args)
        from_box = {j.job_id for j in self.live_jobs() if j.from_box}
        for i in ids:
            if i.split("_")[0] not in from_box:
                raise Refused(
                    f"scancel: error: job {i} is not a running or pending job submitted from a walls box; "
                    "only those can be cancelled from a box")
        return self._run([self.tools["scancel"], *options, *ids])

    def _sbatch(self, cwd: str, args: List[str], env: List[Tuple[str, str]],
                ask_script: Callable[[str], str]) -> Tuple[int, bytes, bytes]:
        if not cwd.startswith("/") or any(c in cwd for c in "\n\r\0"):
            raise Refused("walls: sbatch: the working directory is not an absolute path")
        cmd = slurm.parse_sbatch(args)
        script: Optional[str] = None
        if cmd.source == "file":
            script = ask_script(f"want file {cmd.script_index}")
        elif cmd.source == "stdin":
            script = ask_script("want stdin")
        plan = slurm.plan_sbatch(cmd, script, self.limits)
        job_env = slurm.render_env_file(slurm.job_environment(plan.export, env))
        warnings = "".join(w + "\n" for w in plan.warnings).encode()

        fixed = ["--export=NIL", "--nodes=1", f"--job-name={plan.job_name}"]
        if plan.test_only:
            code, out, err = self._run([self.tools["sbatch"], "--test-only", *fixed, *plan.options,
                                        f"--chdir={self.root}", str(self.wrapper), str(self.root)])
            return code, out, warnings + err

        with self._locked():
            live = self.live_jobs()
            from_box = sum(j.tasks for j in live if j.from_box)
            if from_box + plan.njobs > self.limits.max_jobs:
                raise Refused(
                    f"walls: sbatch: {from_box} job(s) from boxes are pending or running and this would add "
                    f"{plan.njobs}, over the limit (slurm.max_jobs = {self.limits.max_jobs}). Wait for jobs "
                    "to finish, or raise it on the host: walls config set slurm.max_jobs VALUE")
            today = self._submissions_today()
            if today >= self.limits.max_submissions_per_day:
                raise Refused(
                    f"walls: sbatch: {today} submissions were made from boxes today, the limit "
                    f"(slurm.max_submissions_per_day = {self.limits.max_submissions_per_day}). To raise "
                    "it, run on the host: walls config set slurm.max_submissions_per_day VALUE")
            mine = {j.job_id for j in live}
            for dep in plan.dependencies:
                if dep not in mine:
                    raise Refused(f"walls: sbatch: job {dep} in --dependency is not one of your pending or running jobs")

            number, job_dir = self._new_job_dir()
            spec = {
                "version": 1,
                "argv": self.template.argv,
                "scaffold": self.template.scaffold,
                "cwd": plan.chdir if plan.chdir and plan.chdir.startswith("/") else
                       os.path.normpath(os.path.join(cwd, plan.chdir or ".")),
                "submit_dir": cwd,
                "args": plan.script_args,
                "output": plan.output, "error": plan.error, "input": plan.input, "append": plan.append,
                "job_name": plan.job_name,
            }
            _write_atomic(job_dir / "script", plan.script, 0o500)
            _write_atomic(job_dir / "env", job_env, 0o400)
            _write_atomic(job_dir / "rcfile", self.template.rcfile_text, 0o400)
            _write_atomic(job_dir / "spec.json", json.dumps(spec), 0o400)
            log = "wrapper-%A_%a.log" if plan.is_array else "wrapper-%j.log"
            argv = [self.tools["sbatch"], "--parsable", *fixed, f"--chdir={job_dir}", f"--output={log}",
                    f"--error={log}", f"--comment={slurm.COMMENT_PREFIX}{number}", *plan.options,
                    str(self.wrapper), str(job_dir)]
            code, out, err = self._run(argv)
            job_id = out.decode("utf-8", "replace").strip().split(";")[0]
            if code != 0 or not re.fullmatch(r"\d+", job_id):
                shutil.rmtree(job_dir, ignore_errors=True)
                return code or 1, b"", warnings + err
            _write_atomic(job_dir / "jobid", job_id + "\n", 0o400)
            self._count_submission()
        problem = self._read_back(job_id)
        if problem:
            self._run([self.tools["scancel"], job_id])
            raise Refused(f"walls: sbatch: job {job_id} was cancelled again: {problem}")
        if plan.parsable:
            return 0, f"{job_id}\n".encode(), warnings + err
        hint = (f"walls: messages from Slurm about this job (time limit, memory) are not in its output "
                f"file; see them with: walls-job-log {job_id}\n").encode()
        return 0, f"Submitted batch job {job_id}\n".encode(), warnings + err + hint

    def _new_job_dir(self) -> Tuple[int, Path]:
        jobs = self.root / "jobs"
        number = max((int(p.name) for p in jobs.iterdir() if p.name.isdigit()), default=0)
        while True:
            number += 1
            try:
                (jobs / str(number)).mkdir(mode=0o700)
                return number, jobs / str(number)
            except FileExistsError:
                continue

    def _submissions_today(self) -> int:
        try:
            data = json.loads((self.root / "submissions.json").read_text())
        except (OSError, ValueError):
            return 0
        return int(data.get("count", 0)) if data.get("date") == datetime.date.today().isoformat() else 0

    def _count_submission(self) -> None:
        data = {"date": datetime.date.today().isoformat(), "count": self._submissions_today() + 1}
        _write_atomic(self.root / "submissions.json", json.dumps(data), 0o600)

    def _read_back(self, job_id: str) -> Optional[str]:
        """Check a submitted job against the limits, as Slurm now has it.

        A site's submit filter on the controller can change a job after
        walls checked it.  Returns what is over a limit, or None.  A job
        that cannot be read (already finished, or squeue failed) passes.
        """
        code, out, _ = self._run([self.tools["squeue"], "--noheader", f"--jobs={job_id}",
                                  "--format=%l|%C|%D"])
        if code != 0:
            return None
        for line in out.decode("utf-8", "replace").splitlines():
            parts = line.strip().split("|")
            if len(parts) != 3:
                continue
            limit, cpus, nodes = parts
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
        return None

    def _job_log(self, args: List[str]) -> Tuple[int, bytes, bytes]:
        if len(args) != 1 or not slurm.JOBID_RE.match(args[0]):
            raise Refused("usage: walls-job-log JOBID")
        base = args[0].split("_")[0]
        for job_dir in sorted((self.root / "jobs").iterdir(), key=lambda p: p.name, reverse=True):
            try:
                if (job_dir / "jobid").read_text().strip() != base:
                    continue
            except OSError:
                continue
            want = f"wrapper-{args[0]}" if "_" in args[0] else f"wrapper-{base}"
            logs = sorted(p for p in job_dir.glob("wrapper-*.log") if p.name.startswith(want))
            if not logs:
                return 0, b"", f"walls-job-log: job {args[0]} has written no log yet\n".encode()
            out = b""
            for p in logs:
                data = p.read_bytes()[-MAX_LOG:]
                out += (f"== {p.name}\n".encode() if len(logs) > 1 else b"") + _sanitise(data)
            return 0, out[-MAX_LOG:], b""
        raise Refused(f"walls-job-log: job {args[0]} was not submitted from a walls box")


# --------------------------------------------------------------------------
# Protocol
# --------------------------------------------------------------------------

def _sanitise(data: bytes) -> bytes:
    """Drop control characters (terminal escapes) from a log, keeping tabs and newlines."""
    return bytes(b for b in data if b in (9, 10) or 32 <= b != 127)


def _b64(line: bytes) -> str:
    try:
        return base64.b64decode(line, validate=True).decode("utf-8", "surrogateescape")
    except ValueError as exc:
        raise Refused("malformed request") from exc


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
        raise Refused("sbatch: error: Batch script is too large")
    key, _, value = line[:-1].partition(b" ")
    if key == b"noscript":
        raise Refused(_b64(value))
    if key != b"script":
        raise Refused("malformed request")
    return _b64(value)


def _reply(conn: socket.socket, code: int, out: bytes, err: bytes) -> None:
    chunks = []
    for tag, data in ((b"o ", out), (b"e ", err)):
        for k in range(0, len(data), 32768):
            chunks.append(tag + base64.b64encode(data[k:k + 32768]) + b"\n")
    chunks.append(f"x {code & 255}\n".encode())
    try:
        conn.sendall(b"".join(chunks))
    except OSError:
        pass


# --------------------------------------------------------------------------
# Running a job (on the compute node, outside the box it starts)
# --------------------------------------------------------------------------

_JOB_SHELL = r'''
. /walls/bashrc
. /walls/job/env
. /walls/job/vars
cd "$WALLS_CWD" || { echo "walls: cannot change to $WALLS_CWD" >&2; exit 1; }
if [ "$WALLS_APPEND" = 1 ]; then exec >>"$WALLS_OUT"; else exec >"$WALLS_OUT"; fi || exit 1
if [ "$WALLS_ERR" = "$WALLS_OUT" ]; then exec 2>&1
elif [ "$WALLS_APPEND" = 1 ]; then exec 2>>"$WALLS_ERR"; else exec 2>"$WALLS_ERR"; fi || exit 1
exec <"$WALLS_IN" || exit 1
unset WALLS_CWD WALLS_OUT WALLS_ERR WALLS_IN WALLS_APPEND
exec "$@"
'''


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
    spec_path = os.path.realpath(spec_dir)
    if not _is_within(spec_path, str(ledger_root() / "jobs")) or spec_path == str(ledger_root() / "jobs"):
        raise LaunchError(f"{spec_dir} is not a job folder of walls")
    with open(os.path.join(spec_path, "spec.json")) as fh:
        spec = json.load(fh)
    if spec.get("version") != 1:
        raise LaunchError(f"{spec_path}/spec.json was written by another version of walls")
    argv = list(spec["argv"])
    image = argv.pop()
    tmp = environ.get("TMPDIR") or "/tmp"
    work = os.path.join(tmp, "walls-work")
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
    variables = {k: v for k, v in sorted(environ.items()) if _SLURM_PASS_RE.match(k)}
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
    vars_path = os.path.join(tmp, "walls-job-vars")
    argv += [
        "--bind", os.path.join(spec_path, "script") + f":{JOB_SCRIPT_IN_BOX}:ro",
        "--bind", os.path.join(spec_path, "env") + f":{JOB_ENV_IN_BOX}:ro",
        "--bind", f"{vars_path}:{JOB_VARS_IN_BOX}:ro",
        image, "bash", "-c", _JOB_SHELL, "walls", JOB_SCRIPT_IN_BOX, *spec["args"],
    ]
    return argv, vars_path, slurm.render_env_file(variables.items())


def job_run(spec_dir: str) -> None:
    """Run a submitted job: start its box and replace this process with it."""
    argv, vars_path, vars_text = job_argv(spec_dir, dict(os.environ))
    with open(os.path.join(os.path.realpath(spec_dir), "spec.json")) as fh:
        scaffold = json.load(fh).get("scaffold")
    if scaffold:
        os.makedirs(scaffold, exist_ok=True)
    os.makedirs(argv[argv.index("--workdir") + 1], exist_ok=True)
    with open(vars_path, "w") as fh:
        fh.write(vars_text)
    if not fresh_session_keyring():
        print("walls: warning: could not give the job's box its own session keyring", file=sys.stderr)
    sys.stdout.flush()
    os.execv(argv[0], argv)


# --------------------------------------------------------------------------
# Setting up Slurm access for a box
# --------------------------------------------------------------------------

@dataclass
class Session:
    """A box with Slurm access, ready to start: its launch and its broker."""

    launch: Launch
    broker: Optional[Broker]
    warnings: List[str]


def open_session(build: Callable[..., Launch], cfg: Config, dry_run: bool = False) -> Session:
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
    limits = slurm.Limits.from_config(cfg["slurm"])
    warnings: List[str] = []
    if not limits.account:
        warnings.append("Slurm access is on with no account set (slurm.account): jobs go to your "
                        "default account")
    if dry_run:
        launch = build(slurm_bin="<run folder>/bin", slurm_run="<run folder>/run")
        warnings.append("dry run: a Slurm broker would run beside this box")
        return Session(launch, None, warnings)

    tools = resolve_tools(cfg)
    probe = build(aliases=[], host_prompt="")  # only its mounts and image are looked at
    apptainer = shutil.which(probe.argv[0]) or probe.argv[0]
    apptainer = os.path.realpath(apptainer)
    check_safe(probe, tools, apptainer)
    if not image_has_perl(apptainer, probe.image):
        raise LaunchError(
            f"Slurm access is on (slurm.enabled), but the image {probe.image} has no perl with the "
            "modules IO::Socket::UNIX and MIME::Base64, which the Slurm commands in a box need. "
            "Use an image that has them, or 'walls --no-slurm'.")
    _root, _wrapper, stubs = ensure_ledger()
    job = build(slurm_bin=str(stubs), pass_env=False, command=(), aliases=[], host_prompt="",
                apptainer=apptainer, private_pid=True)
    template = JobTemplate(argv=job.box_argv, rcfile_text=job.rcfile_text, scaffold=job.scaffold)
    run_dir = make_run_dir()
    try:
        launch = build(slurm_bin=str(run_dir / "bin"), slurm_run=str(run_dir / "run"))
        broker = Broker(limits, tools, template, run_dir)
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise
    return Session(launch, broker, warnings)
