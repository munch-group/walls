"""What a box may ask Slurm for: option tables, parsers and limit checks.

Everything here is a pure function.  Nothing reads a file, starts a process
or looks at the environment, so the rules can be tested exhaustively.  The
broker (`walls.broker`) calls these functions and runs the real Slurm
commands.

The approach is the same for every command: the arguments a box sends are
parsed with walls' own table of known options, anything not in the table is
refused by name, every value is checked and brought to a canonical form, and
the real command line is then built from those canonical values.  Nothing a
box sends is passed on as it came.
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple


class PolicyError(Exception):
    """A request that is malformed or asks for more than a box may have."""


#: Names of jobs, partitions, accounts and the like.
NAME_RE = re.compile(r"^[A-Za-z0-9._+-]{1,128}$")
#: A job id, optionally with an array task: ``123`` or ``123_4``.
JOBID_RE = re.compile(r"^\d{1,12}(_\d{1,7})?$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Largest script a box may submit (Slurm's own default limit is 4 MiB).
MAX_SCRIPT = 4 * 1024 * 1024
#: Largest environment carried into a job.
MAX_ENV = 1024 * 1024
#: Longest value of one option, in bytes.  The values end up on the command
#: line of the real Slurm command, where one argument over 128 KiB makes the
#: command fail to start.  ``--wrap`` and ``--export`` never get there (they
#: become the job's script and environment file) and have a larger limit.
MAX_VALUE = 4096
#: Most job ids one ``--dependency`` may name.
MAX_DEPENDENCIES = 100

#: What Slurm puts in ``%a`` for a job that is not an array task.
NO_ARRAY_TASK = "4294967294"


# --------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------

def parse_time(text: str) -> int:
    """Return a Slurm time limit in whole minutes (rounded up).

    Accepts the formats of ``sbatch --time``: ``minutes``,
    ``minutes:seconds``, ``hours:minutes:seconds``, ``days-hours``,
    ``days-hours:minutes`` and ``days-hours:minutes:seconds``.  Zero,
    ``UNLIMITED`` and ``INFINITE`` mean "no limit" to Slurm and are refused.
    """
    m = re.fullmatch(r"(?:(\d{1,4})-)?(\d{1,7})(?::(\d{1,7}))?(?::(\d{1,7}))?", text.strip())
    if not m:
        raise PolicyError(f"{text!r} is not a time limit walls accepts (for example 30, 1:30:00 or 1-12)")
    days, a, b, c = m.groups()
    if days is not None:
        hours, minutes, seconds = int(a), int(b or 0), int(c or 0)
    elif c is not None:
        hours, minutes, seconds = int(a), int(b), int(c)
    elif b is not None:
        hours, minutes, seconds = 0, int(a), int(b)
    else:
        hours, minutes, seconds = 0, int(a), 0
    total = ((int(days or 0) * 24 + hours) * 60 + minutes) * 60 + seconds
    if total <= 0:
        raise PolicyError("a time limit of zero means 'no limit' to Slurm and is not allowed")
    return -(-total // 60)


def format_time(minutes: int) -> str:
    """Return *minutes* as ``[D-]HH:MM:00``, for messages."""
    days, rest = divmod(minutes, 24 * 60)
    text = f"{rest // 60:02d}:{rest % 60:02d}:00"
    return f"{days}-{text}" if days else text


def parse_mem(text: str) -> int:
    """Return a Slurm memory size in megabytes (rounded up).

    Accepts a whole number with an optional unit ``K``, ``M``, ``G`` or ``T``
    (megabytes without one).  Zero means "all memory of the node" to Slurm
    and is refused.
    """
    m = re.fullmatch(r"(\d{1,12})([KMGT]?)B?", text.strip().upper())
    if not m:
        raise PolicyError(f"{text!r} is not a memory size walls accepts (for example 800M or 4G)")
    n, unit = int(m.group(1)), m.group(2)
    mb = {"K": -(-n // 1024), "": n, "M": n, "G": n * 1024, "T": n * 1024 * 1024}[unit]
    if mb <= 0:
        raise PolicyError("a memory size of zero means 'all memory of the node' to Slurm and is not allowed")
    return mb


def format_mem(mb: int) -> str:
    """Return *mb* megabytes as ``4G`` or ``800M``, for messages."""
    return f"{mb // 1024}G" if mb % 1024 == 0 else f"{mb}M"


def parse_array(text: str) -> int:
    """Return the number of tasks in an ``sbatch --array`` specification.

    Accepts lists of indexes and ranges with an optional step, and a
    trailing ``%N`` limit on tasks running at once: ``0-15``, ``1,3,5-9``,
    ``0-15:4``, ``0-15%4``.
    """
    bad = PolicyError(f"{text!r} is not an array specification walls accepts (for example 0-15 or 1,3,5-9%2)")
    spec, sep, throttle = text.partition("%")
    if sep and not re.fullmatch(r"[1-9]\d{0,6}", throttle):
        raise bad
    indexes: set = set()
    for part in spec.split(","):
        m = re.fullmatch(r"(\d{1,7})(?:-(\d{1,7})(?::([1-9]\d{0,6}))?)?", part)
        if not m:
            raise bad
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) is not None else lo
        step = int(m.group(3) or 1)
        if hi < lo:
            raise bad
        if (hi - lo) // step + len(indexes) > 1_000_000:
            raise PolicyError("the array is too large")
        indexes.update(range(lo, hi + 1, step))
    return len(indexes)


# --------------------------------------------------------------------------
# Option tables
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Opt:
    """One command-line option walls knows.

    ``arg`` is ``"yes"``, ``"no"`` or ``"optional"`` (a value only as
    ``--name=value``).  ``action`` is ``"allow"``, ``"drop"`` (accepted and
    left out, silently) or ``"ignore"`` (left out with a warning).  ``check``
    returns the canonical form of a value or raises `PolicyError`.  ``limit``
    is the longest value accepted, in bytes.
    """

    name: str
    short: str = ""
    arg: str = "yes"
    action: str = "allow"
    check: Optional[Callable[[str], str]] = None
    limit: int = MAX_VALUE


def _text(limit: int = 4096) -> Callable[[str], str]:
    def check(v: str) -> str:
        if not v or len(v) > limit:
            raise PolicyError("the value is empty or too long")
        return v
    return check


def _name(v: str) -> str:
    if not NAME_RE.fullmatch(v):
        raise PolicyError(f"{v!r} has characters walls does not accept (letters, digits and . _ + - only)")
    return v


def _names(v: str) -> str:
    return ",".join(_name(x) for x in v.split(","))


def _posint(v: str) -> str:
    if not re.fullmatch(r"[1-9]\d{0,5}", v):
        raise PolicyError(f"{v!r} is not a positive whole number")
    return v


def _time(v: str) -> str:
    return str(parse_time(v))


def _mem(v: str) -> str:
    return f"{parse_mem(v)}M"


def _array(v: str) -> str:
    parse_array(v)
    return v


def _one_node(v: str) -> str:
    if v not in ("1", "1-1"):
        raise PolicyError("only single-node jobs can be submitted from a box (--nodes=1)")
    return "1"


def _constraint(v: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.&|-]{1,256}", v):
        raise PolicyError(f"{v!r} is not a constraint walls accepts (feature names joined by & or |)")
    return v


def _open_mode(v: str) -> str:
    if v not in ("append", "truncate"):
        raise PolicyError("--open-mode must be append or truncate")
    return v


_DEP_TYPES = ("after", "afterany", "afterok", "afternotok", "aftercorr")


def _dependency(v: str) -> str:
    """Check a dependency and return it with repeated job ids left out."""
    parts: List[str] = []
    seen: set = set()
    for part in v.split(","):
        kind, _, ids = part.partition(":")
        if kind not in _DEP_TYPES or not ids or not all(JOBID_RE.fullmatch(i) for i in ids.split(":")):
            raise PolicyError(
                f"{v[:200]!r} is not a dependency walls accepts ({', '.join(_DEP_TYPES)}, "
                "each followed by :jobid[:jobid...])")
        fresh = [i for i in dict.fromkeys(ids.split(":")) if (kind, i) not in seen]
        seen.update((kind, i) for i in fresh)
        if fresh:
            parts.append(":".join([kind, *fresh]))
    value = ",".join(parts)
    if len(dependency_ids(value)) > MAX_DEPENDENCIES:
        raise PolicyError(f"a dependency may name at most {MAX_DEPENDENCIES} jobs")
    return value


def dependency_ids(value: str) -> List[str]:
    """Return the job ids (without array task) named in a checked dependency, each once."""
    return list(dict.fromkeys(i.split("_")[0] for part in value.split(",") for i in part.split(":")[1:]))


def _jobids(v: str) -> str:
    for i in v.split(","):
        if not re.fullmatch(r"\d{1,12}(_\d{1,7})?(\.(batch|extern|\d{1,7}))?", i):
            raise PolicyError(f"{i!r} is not a job id")
    return v


def _pattern(v: str) -> str:
    check_pattern(v)
    return _text()(v)


def _signal(v: str) -> str:
    s = v.upper()
    s = s[3:] if s.startswith("SIG") else s
    if s not in ("TERM", "INT", "KILL", "USR1", "USR2", "CONT", "STOP"):
        raise PolicyError(f"signal {v!r} is not allowed")
    return s


def _printable(limit: int = 1024) -> Callable[[str], str]:
    def check(v: str) -> str:
        if not v or len(v) > limit or any(ord(c) < 32 or ord(c) == 127 for c in v):
            raise PolicyError("the value is empty, too long or has control characters")
        return v
    return check


def _word(chars: str, limit: int = 1024) -> Callable[[str], str]:
    pattern = re.compile(rf"[{chars}]{{1,{limit}}}")

    def check(v: str) -> str:
        if not pattern.fullmatch(v):
            raise PolicyError(f"{v!r} has characters walls does not accept here")
        return v
    return check


def _table(*opts: Opt) -> Dict[str, Opt]:
    return {o.name: o for o in opts}


SBATCH = _table(
    Opt("job-name", "J", check=_name),
    Opt("time", "t", check=_time),
    Opt("cpus-per-task", "c", check=_posint),
    Opt("ntasks", "n", check=_posint),
    Opt("ntasks-per-node", check=_posint),
    Opt("nodes", "N", check=_one_node),
    Opt("mem", check=_mem),
    Opt("mem-per-cpu", check=_mem),
    Opt("partition", "p", check=_names),
    Opt("account", "A", check=_name),
    Opt("array", "a", check=_array),
    Opt("dependency", "d", check=_dependency),
    Opt("output", "o", check=_pattern),
    Opt("error", "e", check=_pattern),
    Opt("input", "i", check=_pattern),
    Opt("open-mode", check=_open_mode),
    Opt("chdir", "D", check=_text()),
    Opt("export", check=_text(65536), limit=65536),
    Opt("constraint", "C", check=_constraint),
    Opt("wrap", check=_text(65536), limit=65536),
    Opt("parsable", arg="no"),
    Opt("group", limit=4096),
    Opt("test-only", arg="no"),
    Opt("wait", "W", arg="no"),
    Opt("quiet", "Q", arg="no", action="drop"),
    Opt("verbose", "v", arg="no", action="drop"),
    Opt("mail-type", action="ignore"),
    Opt("mail-user", action="ignore"),
    Opt("comment", action="ignore"),
    Opt("get-user-env", arg="optional", action="ignore"),
)

# --- what squeue and sacct may show ---------------------------------------
#
# A box sees all of the user's jobs in squeue and sacct, also the ones
# another walled folder or the user's own shell submitted.  A job's submit
# line, working folder, script and comments can hold what the box must not
# read, so the fields a box may ask for are on a list.  A list of what is
# allowed, not of what is hidden: sacct takes a field name by any prefix and
# without regard to case, squeue has three ways to name a field, and a
# newer Slurm adds fields.

#: ``squeue --format`` letters a box may use (ids, names, state, times,
#: resources, partition, account, QOS, reason, nodes, priority).  Not on
#: it: ``o`` (command), ``Z`` (working folder), ``k`` (comment) and whatever
#: else there is.
SQUEUE_LETTERS = frozenset("iAaFKjTtMlLDCmPqrRNuUVSepQEBbcfyYvn")

#: ``squeue --Format`` names a box may use, in lower case.
SQUEUE_NAMES = frozenset("""
    account arrayjobid arraytaskid batchhost cluster cpus-per-task dependency eligibletime endtime
    exit_code feature gres jobarrayid jobid mincpus minmemory name nice nodelist numcpus numnodes
    numtasks partition priority prioritylong qos reason reasonlist restartcnt schednodes starttime
    state statecompact submittime timeleft timelimit timeused tres-alloc tres-per-node userid
    username
""".split())

#: Every ``sacct --format`` field of Slurm 25.11 (``sacct --helpformat``):
#: a prefix is looked up among all of them, as sacct does.
SACCT_FIELDS = tuple("""
    Account AdminComment AllocCPUS AllocNodes AllocTRES AssocID AveCPU AveCPUFreq AveDiskRead
    AveDiskWrite AvePages AveRSS AveVMSize BlockID Cluster Comment Constraints ConsumedEnergy
    ConsumedEnergyRaw Container CPUTime CPUTimeRAW DBIndex DerivedExitCode Elapsed ElapsedRaw
    Eligible End ExitCode Extra FailedNode Flags GID Group JobID JobIDRaw JobName Layout Licenses
    MaxDiskRead MaxDiskReadNode MaxDiskReadTask MaxDiskWrite MaxDiskWriteNode MaxDiskWriteTask
    MaxPages MaxPagesNode MaxPagesTask MaxRSS MaxRSSNode MaxRSSTask MaxVMSize MaxVMSizeNode
    MaxVMSizeTask McsLabel MinCPU MinCPUNode MinCPUTask NCPUS NNodes NodeList NTasks Partition
    Planned PlannedCPU PlannedCPURAW Priority QOS QOSRAW QOSREQ Reason ReqCPUFreq ReqCPUFreqGov
    ReqCPUFreqMax ReqCPUFreqMin ReqCPUS ReqMem ReqNodes ReqTRES Reservation ReservationId
    ReqReservation Restarts SegmentSize SLUID Start State StdErr StdIn StdOut Submit SubmitLine
    Suspended SystemComment SystemCPU Timelimit TimelimitRaw TotalCPU TRESUsageInAve TRESUsageInMax
    TRESUsageInMaxNode TRESUsageInMaxTask TRESUsageInMin TRESUsageInMinNode TRESUsageInMinTask
    TRESUsageInTot TRESUsageOutAve TRESUsageOutMax TRESUsageOutMaxNode TRESUsageOutMaxTask
    TRESUsageOutMin TRESUsageOutMinNode TRESUsageOutMinTask TRESUsageOutTot UID User UserCPU WCKey
    WCKeyID WorkDir
""".split())
#: The ones a box may not ask for, in lower case.
SACCT_HIDDEN = frozenset({"admincomment", "comment", "systemcomment", "container", "extra", "stderr",
                          "stdin", "stdout", "submitline", "workdir", "constraints", "licenses",
                          "mcslabel", "wckey", "wckeyid", "reservation", "reservationid",
                          "reqreservation"})

#: Keys of one job that ``squeue --json`` and ``sacct --json`` answers keep.
JSON_JOB_KEYS = frozenset({
    # both
    "job_id", "name", "account", "partition", "qos", "user", "group", "cluster", "priority", "nodes",
    "exit_code", "derived_exit_code", "flags", "time", "state", "tres", "array", "het", "hold",
    "restart_cnt", "allocation_nodes", "kill_request_user", "required", "association",
    # squeue
    "array_job_id", "array_task_id", "array_task_string", "array_max_tasks", "job_state", "state_reason",
    "state_description", "user_name", "user_id", "group_name", "group_id", "submit_time", "start_time",
    "end_time", "eligible_time", "time_limit", "time_minimum", "node_count", "cpus", "tasks",
    "cpus_per_task", "memory_per_node", "memory_per_cpu", "minimum_cpus_per_node", "batch_host",
    "dependency", "nice", "tres_req_str", "tres_alloc_str", "tres_per_node", "het_job_id",
    "het_job_offset", "scheduled_nodes", "requeue", "restart_cnt", "suspend_time", "pre_sus_time",
    "preempt_time", "deadline", "last_sched_evaluation", "accrue_time", "billable_tres",
})
#: Keys of the whole answer that are kept; ``meta`` holds the command line of the real call.
JSON_TOP_KEYS = ("jobs", "errors", "warnings", "last_update", "last_backfill")


def _squeue_format(v: str) -> str:
    """Check a ``squeue --format`` value: ``%[[.]size]letter`` with letters on the list."""
    _printable()(v)
    if "%all" in v.lower():
        raise PolicyError("'%all' is not available in a box: name the fields")
    at = 0
    while True:
        at = v.find("%", at)
        if at < 0:
            return v
        m = re.compile(r"%\.?\d{0,4}([A-Za-z])").match(v, at)
        if not m:
            raise PolicyError(f"cannot read the field at {v[at:at + 6]!r}")
        if m.group(1) not in SQUEUE_LETTERS:
            raise PolicyError(f"the field %{m.group(1)} is not shown in a box (a job's command, working "
                              "folder and comment are not; 'scontrol show job ID' shows them for a job "
                              "of this box)")
        at = m.end()


def _squeue_names(v: str) -> str:
    """Check a ``squeue --Format`` value: ``name[:[.]size]`` items with names on the list."""
    _printable()(v)
    for item in v.split(","):
        m = re.fullmatch(r"\s*([A-Za-z_-]+)(:\.?\d{0,4}[^,:]{0,8})?\s*", item)
        if not m:
            raise PolicyError(f"cannot read the field {item!r}")
        if m.group(1).lower() not in SQUEUE_NAMES:
            raise PolicyError(f"the field {m.group(1)} is not shown in a box")
    return v


def _squeue_sort(v: str) -> str:
    _word("A-Za-z,+-")(v)
    for letter in re.sub(r"[,+-]", "", v):
        if letter not in SQUEUE_LETTERS:
            raise PolicyError(f"jobs cannot be sorted by %{letter} in a box")
    return v


def _sacct_format(v: str) -> str:
    """Check a ``sacct --format`` value: every name, read as sacct reads it, is one a box may see.

    sacct takes a name without regard to case and by any prefix.  A name
    passes when it is a field a box may see, or a prefix of such fields
    only; so ``job`` passes and ``s`` (which could be ``SubmitLine``) does
    not.  ``ALL`` is refused.
    """
    _word("A-Za-z0-9%,._+-")(v)
    for item in v.split(","):
        name = item.split("%", 1)[0].lower()
        if not name:
            raise PolicyError(f"cannot read the field {item!r}")
        if name == "all":
            raise PolicyError("'ALL' is not available in a box: name the fields")
        known = [f.lower() for f in SACCT_FIELDS]
        if name in known:
            matches = [name]
        else:
            matches = [f for f in known if f.startswith(name)]
        if not matches:
            raise PolicyError(f"walls does not know the sacct field {item!r}")
        hidden = [f for f in matches if f in SACCT_HIDDEN]
        if hidden:
            raise PolicyError(f"the field {item!r} is not shown in a box"
                              + ("" if matches == hidden else f" (it could stand for {hidden[0]}: write the "
                                                               "name out)"))
    return v


def filter_json(text: str) -> str:
    """Write a ``squeue --json`` or ``sacct --json`` answer again from the keys a box may see.

    Raises
    ------
    PolicyError
        If the text is not such an answer.
    """
    try:
        data = json.loads(text)
        jobs = data["jobs"]
        if not isinstance(data, dict) or not isinstance(jobs, list):
            raise ValueError("no list of jobs")
        out = {k: data[k] for k in JSON_TOP_KEYS if k in data and k != "jobs"}
        out["jobs"] = [{k: v for k, v in job.items() if k in JSON_JOB_KEYS} for job in jobs
                       if isinstance(job, dict)]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PolicyError(f"walls: cannot read the JSON answer ({exc!r})") from exc
    return json.dumps(out, indent=2) + "\n"


SQUEUE = _table(
    Opt("format", "o", check=_squeue_format),
    Opt("Format", "O", check=_squeue_names),
    Opt("noheader", "h", arg="no"),
    Opt("long", "l", arg="no"),
    Opt("array", "r", arg="no"),
    Opt("all", "a", arg="no"),
    Opt("start", arg="no"),
    Opt("states", "t", check=_word("A-Za-z_,")),
    Opt("sort", "S", check=_squeue_sort),
    Opt("jobs", "j", check=_jobids),
    Opt("name", "n", check=_names),
    Opt("partition", "p", check=_names),
    Opt("account", "A", check=_names),
    Opt("json", arg="optional", check=_word("A-Za-z0-9_.+-")),
    # walls always asks for the user's own jobs; these are accepted and left out
    Opt("me", arg="no", action="drop"),
    Opt("user", "u", action="drop"),
)

SACCT = _table(
    Opt("jobs", "j", check=_jobids),
    Opt("format", "o", check=_sacct_format),
    Opt("noheader", "n", arg="no"),
    Opt("parsable2", "P", arg="no"),
    Opt("parsable", "p", arg="no"),
    Opt("allocations", "X", arg="no"),
    Opt("long", "l", arg="no"),
    Opt("brief", "b", arg="no"),
    Opt("starttime", "S", check=_word("A-Za-z0-9:/.+-")),
    Opt("endtime", "E", check=_word("A-Za-z0-9:/.+-")),
    Opt("state", "s", check=_word("A-Za-z_,")),
    Opt("name", check=_names),
    Opt("units", check=_word("KMGTP", 1)),
    Opt("delimiter", check=_printable(8)),
    Opt("json", arg="optional", check=_word("A-Za-z0-9_.+-")),
    Opt("user", "u", action="drop"),
)

SINFO = _table(
    Opt("format", "o", check=_printable()),
    Opt("Format", "O", check=_printable()),
    Opt("noheader", "h", arg="no"),
    Opt("Node", "N", arg="no"),
    Opt("summarize", "s", arg="no"),
    Opt("long", "l", arg="no"),
    Opt("all", "a", arg="no"),
    Opt("exact", "e", arg="no"),
    Opt("responding", "r", arg="no"),
    Opt("list-reasons", "R", arg="no"),
    Opt("partition", "p", check=_names),
    Opt("states", "t", check=_word("A-Za-z_,*~#$@+-")),
    Opt("nodes", "n", check=_word(r"A-Za-z0-9_.,\[\]-")),
    Opt("json", arg="optional", check=_word("A-Za-z0-9_.+-")),
    Opt("yaml", arg="optional", check=_word("A-Za-z0-9_.+-")),
)

SCONTROL = _table(
    Opt("details", "d", arg="no"),
)

SCANCEL = _table(
    Opt("signal", "s", check=_signal),
    Opt("verbose", "v", arg="no"),
    Opt("quiet", "Q", arg="no"),
    Opt("batch", "b", arg="no"),
    Opt("full", "f", arg="no"),
)

#: Why some options people commonly try are refused.
_REFUSAL_HINTS = {
    "oneliner": "one-line output is not available in a box",
    "yaml": "YAML output is not available in a box; --json is",
    "gres": "GPUs and other generic resources cannot be requested from a box yet",
    "gpus": "GPUs cannot be requested from a box yet",
    "qos": "a QOS cannot be chosen from a box",
    "iterate": "repeating output is not available in a box; call the command again instead",
    "help": "the options a box may use are in the walls documentation; 'walls-limits' prints what may be "
            "submitted from this box and how much is left",
}


def _refuse(cmd: str, shown: str, name: str) -> PolicyError:
    hint = _REFUSAL_HINTS.get(name)
    return PolicyError(f"walls: {cmd} option {shown} is not allowed in a box" + (f": {hint}" if hint else ""))


Parsed = List[Tuple[str, Optional[str]]]


def parse_options(
    cmd: str,
    args: Sequence[str],
    table: Dict[str, Opt],
    stop_at_positional: bool = False,
) -> Tuple[Parsed, List[str], List[str], Optional[int]]:
    """Parse *args* against *table*.

    Long options must be written in full (``--time``, not ``--tim``), with
    the value after ``=`` or as the next argument.  Short options may be
    bundled, with a value attached or as the next argument.

    Parameters
    ----------
    cmd
        The command name, for messages.
    args
        The arguments as the box sent them.
    table
        The options known for this command.
    stop_at_positional
        If True, parsing ends at the first argument that is not an option
        (as ``sbatch`` does at the script name).

    Returns
    -------
    :
        ``(options, ignored, positionals, first)``: the allowed options in
        order as ``(name, canonical value or None)``, the options left out
        with a warning as they were written, the positional arguments, and
        the index in *args* of the first positional (or None).

    Raises
    ------
    PolicyError
        For an option not in the table, a missing or unexpected value, or a
        value that fails its check.
    """
    short = {o.short: o for o in table.values() if o.short}
    options: Parsed = []
    ignored: List[str] = []
    positionals: List[str] = []
    first: Optional[int] = None

    def take(opt: Opt, shown: str, value: Optional[str]) -> None:
        if value is not None:
            if any(c in value for c in "\n\r\0"):
                raise PolicyError(f"walls: {cmd}: the value of {shown} has a line break or NUL")
            if len(value.encode("utf-8", "surrogateescape")) > opt.limit:
                raise PolicyError(f"walls: {cmd}: the value of {shown} is too long (over {opt.limit} bytes)")
            if opt.action == "allow" and opt.check:
                try:
                    value = opt.check(value)
                except PolicyError as exc:
                    raise PolicyError(f"walls: {cmd} {shown}: {exc}") from exc
        if opt.action == "ignore":
            ignored.append(shown)
        elif opt.action == "allow":
            options.append((opt.name, value))
        elif opt.check and value is not None:  # dropped, but still checked
            try:
                opt.check(value)
            except PolicyError as exc:
                raise PolicyError(f"walls: {cmd} {shown}: {exc}") from exc

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            if i + 1 < len(args):
                first = i + 1
                positionals.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name, eq, value = a[2:].partition("=")
            opt = table.get(name)
            if opt is None:
                raise _refuse(cmd, f"--{name}", name)
            if opt.arg == "no":
                if eq:
                    raise PolicyError(f"walls: {cmd}: --{name} takes no value")
                take(opt, f"--{name}", None)
            elif opt.arg == "optional":
                take(opt, f"--{name}", value if eq else None)
            else:
                if not eq:
                    i += 1
                    if i >= len(args):
                        raise PolicyError(f"walls: {cmd}: --{name} needs a value")
                    value = args[i]
                take(opt, f"--{name}", value)
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                opt = short.get(a[j])
                if opt is None:
                    raise _refuse(cmd, f"-{a[j]}", "")
                if opt.arg == "yes":
                    value = a[j + 1:]
                    if not value:
                        i += 1
                        if i >= len(args):
                            raise PolicyError(f"walls: {cmd}: -{opt.short} needs a value")
                        value = args[i]
                    take(opt, f"-{opt.short}", value)
                    break
                take(opt, f"-{opt.short}", None)
                j += 1
        else:
            if first is None:
                first = i
            if stop_at_positional:
                positionals.extend(args[i:])
                break
            positionals.append(a)
        i += 1
    if cmd != "sbatch":  # sbatch's are a script path (never used on the host) and its arguments
        for a in positionals:
            if any(c in a for c in "\n\r\0"):
                raise PolicyError(f"walls: {cmd}: an argument has a line break or NUL")
    return options, ignored, positionals, first


def build_options(options: Parsed) -> List[str]:
    """Return *options* as long-form arguments (``--name=value`` or ``--name``)."""
    return [f"--{n}" if v is None else f"--{n}={v}" for n, v in options]


# --------------------------------------------------------------------------
# Read-only commands and scancel
# --------------------------------------------------------------------------

def plan_query(cmd: str, args: Sequence[str], user: str) -> List[str]:
    """Return the options for the real ``squeue``, ``sacct`` or ``sinfo``.

    ``squeue`` is always restricted to the user's own jobs (``--me``) and
    ``sacct`` to the user's own records (``--user``).  A job selection the
    box gives is kept, so the result is the intersection.

    Raises
    ------
    PolicyError
        For an option that is not allowed, a positional argument, or a
        ``--user`` other than the user's own name.
    """
    table = {"squeue": SQUEUE, "sacct": SACCT, "sinfo": SINFO}[cmd]
    raw = list(args)
    options, _, positionals, _ = parse_options(cmd, raw, table)
    if positionals:
        raise PolicyError(f"walls: {cmd}: unexpected argument {positionals[0]!r}")
    _check_user_option(cmd, raw, table, user)
    forced = {"squeue": ["--me"], "sacct": [f"--user={user}"], "sinfo": []}[cmd]
    return forced + build_options(options)


def _check_user_option(cmd: str, args: Sequence[str], table: Dict[str, Opt], user: str) -> None:
    """Refuse ``--user``/``-u`` naming anyone but *user* (the option is dropped)."""
    if "user" not in table:
        return
    probe = dict(table)
    probe["user"] = Opt("user", "u", check=lambda v: v)
    for name, value in parse_options(cmd, args, probe)[0]:
        if name == "user" and value != user:
            raise PolicyError(f"walls: {cmd}: only your own jobs ({user}) can be shown in a box")


def plan_scancel(args: Sequence[str]) -> Tuple[List[str], List[str]]:
    """Return ``(options, job ids)`` for the real ``scancel``.

    Job ids are required: cancelling by user, name, partition or account is
    refused, as is ``scancel`` without ids.  Whether the ids belong to jobs
    submitted from a box is checked by the broker.
    """
    options, _, ids, _ = parse_options("scancel", args, SCANCEL)
    if not ids:
        raise PolicyError("walls: scancel: give the ids of the jobs to cancel")
    for i in ids:
        if not JOBID_RE.fullmatch(i):
            raise PolicyError(f"walls: scancel: {i!r} is not a job id")
    return build_options(options), ids


def plan_scontrol(args: Sequence[str]) -> Tuple[List[str], str]:
    """Return ``(options, job id)`` for the real ``scontrol show job``.

    Only ``scontrol [--details] show job ID`` is accepted.  Whether the job
    was submitted from a box is checked by the broker.
    """
    options, _, words, _ = parse_options("scontrol", args, SCONTROL)
    if len(words) != 3 or words[0].lower() != "show" or words[1].lower() not in ("job", "jobid", "jobs"):
        raise PolicyError("walls: scontrol: only 'scontrol show job JOBID' is available in a box")
    if not JOBID_RE.fullmatch(words[2]):
        raise PolicyError(f"walls: scontrol: {words[2]!r} is not a job id")
    return build_options(options), words[2]


_RECORD_FIELD_RE = re.compile(r"(?:^|\s)(JobId|ArrayJobId|ArrayTaskId|BatchHost|UserId)=(\S+)")


def _one_line(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def rewrite_job_records(text: str, spec: dict, user: str) -> str:
    """Make ``scontrol show job`` output describe the job as the box submitted it.

    The real job runs walls' wrapper from a folder outside the box and
    writes to a log there.  The lines that show this (``Command``,
    ``WorkDir``, ``StdOut``, ``StdErr``, ``StdIn``) are replaced with what
    the job does inside its box, taken from *spec* (the job's ``spec.json``),
    and ``SubmitLine`` is left out.

    Raises
    ------
    PolicyError
        If a record belongs to another user.
    """
    cwd = spec["cwd"]
    script = spec.get("script_path") or ""
    command = "(null)"
    if script:
        command = " ".join([posixpath.normpath(posixpath.join(spec["submit_dir"], script)), *spec["args"]])
    out: List[str] = []
    for record in text.split("\n\n"):
        fields = dict(_RECORD_FIELD_RE.findall(record))
        if not fields.get("JobId"):
            out.append(record)
            continue
        if fields.get("UserId", "").split("(")[0] != user:
            raise PolicyError(f"scontrol: job {fields['JobId']} is not one of your jobs")
        task = fields.get("ArrayTaskId")
        names = dict(
            job_id=fields["JobId"], array_job_id=fields.get("ArrayJobId"),
            array_task_id=task if task is None or task.isdigit() else "%a",
            job_name=spec["job_name"], user=user, node=fields.get("BatchHost", "%N"))

        def path(pattern: str) -> str:
            return posixpath.join(cwd, expand_pattern(pattern, **names))

        new = {"Command": command, "WorkDir": cwd, "StdOut": path(spec["output"]),
               "StdErr": path(spec["error"]), "StdIn": path(spec["input"])}
        lines = []
        for line in record.split("\n"):
            key = line.strip().split("=", 1)[0]
            if key == "SubmitLine":
                continue
            if key in new:
                line = line[:len(line) - len(line.lstrip())] + f"{key}={_one_line(new[key])}"
            lines.append(line)
        out.append("\n".join(lines))
    return "\n\n".join(out)


# --------------------------------------------------------------------------
# Output file patterns
# --------------------------------------------------------------------------

_PATTERN_RE = re.compile(r"%(%|(\d{0,2})([A-Za-z]))")
_PATTERN_LETTERS = "jJAaxuN"


def check_pattern(pattern: str) -> None:
    """Refuse a filename pattern with a ``%`` sequence walls does not replace."""
    pos = 0
    while True:
        k = pattern.find("%", pos)
        if k < 0:
            return
        m = _PATTERN_RE.match(pattern, k)
        if not m or (m.group(1) != "%" and m.group(3) not in _PATTERN_LETTERS):
            raise PolicyError(
                f"the filename pattern {pattern!r} uses a % sequence walls does not support "
                "(supported: %j %J %A %a %x %u %N %%)")
        pos = m.end()


def expand_pattern(
    pattern: str, *, job_id: str, array_job_id: Optional[str], array_task_id: Optional[str],
    job_name: str, user: str, node: str,
) -> str:
    """Replace the ``%`` sequences of a checked filename pattern, as Slurm does."""
    values = {
        "j": job_id,
        "J": job_id,
        "A": array_job_id or job_id,
        "a": array_task_id if array_task_id is not None else NO_ARRAY_TASK,
        "x": job_name,
        "u": user,
        "N": node,
    }

    def repl(m: "re.Match[str]") -> str:
        if m.group(1) == "%":
            return "%"
        value = values.get(m.group(3), m.group(0))
        width = m.group(2)
        return value.zfill(int(width)) if width and value.isdigit() else value

    return _PATTERN_RE.sub(repl, pattern)


# --------------------------------------------------------------------------
# Environment of a job
# --------------------------------------------------------------------------

#: Variables of the submitting shell that are not carried into a job: Slurm's
#: own (the job gets fresh ones), per-shell bookkeeping, and names bash treats
#: as read-only.
_ENV_SKIP = {
    "PWD", "OLDPWD", "SHLVL", "_", "TMPDIR", "TMP", "TEMP", "TEMPDIR",
    "UID", "EUID", "PPID", "BASHOPTS", "SHELLOPTS", "BASH_VERSINFO", "BOX",
}
_ENV_SKIP_PREFIX = ("SLURM_", "SBATCH_", "SLURMD_", "WALLS_")


def job_environment(export: Optional[str], client_env: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Return the variables to set in a job's box, per ``sbatch --export``.

    Parameters
    ----------
    export
        The value of ``--export``, or None when it was not given (which
        means ``ALL``, as in Slurm).  ``NONE`` and ``NIL`` give no
        variables; a list such as ``A=1,B`` gives ``A`` with that value and
        ``B`` from the submitting environment; ``ALL,A=1`` gives everything
        plus ``A``.
    client_env
        The environment of the process that ran ``sbatch`` in the box.

    Returns
    -------
    :
        ``(name, value)`` pairs in a stable order.  Names that are not
        valid shell variable names and the ones in the skip list are left
        out.
    """
    client = {k: v for k, v in client_env if _ENV_NAME_RE.fullmatch(k)}
    tokens = ["ALL"] if export is None else [t for t in export.split(",") if t]
    chosen: Dict[str, str] = {}
    if tokens in (["NONE"], ["NIL"]):
        tokens = []
    for tok in tokens:
        name, eq, value = tok.partition("=")
        if tok == "ALL":
            chosen.update(client)
        elif not _ENV_NAME_RE.fullmatch(name):
            raise PolicyError(f"walls: sbatch --export: {name!r} is not a variable name")
        elif eq:
            chosen[name] = value
        elif name in client:
            chosen[name] = client[name]
    out = [(k, v) for k, v in sorted(chosen.items())
           if k not in _ENV_SKIP and not k.startswith(_ENV_SKIP_PREFIX) and "\0" not in v]
    if sum(len(k) + len(v) + 12 for k, v in out) > MAX_ENV:
        raise PolicyError("walls: sbatch: the environment to pass to the job is too large")
    return out


def render_env_file(pairs: Iterable[Tuple[str, str]]) -> str:
    """Return a bash file that exports *pairs* (values quoted, never evaluated)."""
    return "".join(f"export {k}={shlex.quote(v)}\n" for k, v in pairs)


# --------------------------------------------------------------------------
# sbatch
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Limits:
    """The limits for jobs submitted from boxes (see the ``slurm`` settings).

    ``max_jobs`` and ``max_submissions_per_day`` count what the boxes of the
    box's own walled folder have submitted; ``user_max_jobs`` and
    ``user_max_submissions_per_day`` count what all boxes of the user have
    (None: the same number as the folder's limit).
    """

    max_jobs: int = 4
    max_submissions_per_day: int = 20
    user_max_jobs: Optional[int] = None
    user_max_submissions_per_day: Optional[int] = None
    max_time: int = 15          # minutes
    max_cpus: int = 1
    max_mem: int = 1024         # megabytes
    max_array: int = 4
    partitions: Tuple[str, ...] = ()
    account: str = ""
    keep_days: int = 14         # how long a finished job's folder is kept

    @property
    def user_jobs(self) -> int:
        """The cap on live jobs from all the user's boxes."""
        return self.max_jobs if self.user_max_jobs is None else self.user_max_jobs

    @property
    def user_submissions_per_day(self) -> int:
        """The cap on a day's submissions from all the user's boxes."""
        return (self.max_submissions_per_day if self.user_max_submissions_per_day is None
                else self.user_max_submissions_per_day)

    @classmethod
    def from_config(cls, section: dict, user_caps: Optional[Dict[str, int]] = None) -> "Limits":
        """Build the limits from the ``slurm`` section of the configuration.

        Parameters
        ----------
        section
            The effective ``slurm`` settings of the walled folder.
        user_caps
            The limits for all boxes together, by setting name, as worked
            out from the whole configuration (`walls.config.user_caps`).
            Without it, a setting that is ``auto`` is left open (None).
        """
        def user(key: str) -> Optional[int]:
            if user_caps and key in user_caps:
                return int(user_caps[key])
            value = section.get(key, "auto")
            return None if value == "auto" else int(value)

        return cls(
            user_max_jobs=user("user_max_jobs"),
            user_max_submissions_per_day=user("user_max_submissions_per_day"),
            max_jobs=section["max_jobs"],
            max_submissions_per_day=section["max_submissions_per_day"],
            max_time=parse_time(section["max_time"]),
            max_cpus=section["max_cpus"],
            max_mem=parse_mem(section["max_mem"]),
            max_array=section["max_array"],
            partitions=tuple(section["partitions"]),
            account=section["account"],
            keep_days=section.get("keep_days", 14),
        )


@dataclass
class SbatchCommand:
    """An ``sbatch`` command line, parsed but not yet checked against limits."""

    options: Dict[str, Optional[str]]
    ignored: List[str]
    #: ``"wrap"``, ``"file"`` or ``"stdin"``: where the script comes from.
    source: str
    #: Index in the original arguments of the script file (``source == "file"``).
    script_index: Optional[int] = None
    script_path: str = ""
    script_args: List[str] = field(default_factory=list)


@dataclass
class SbatchPlan:
    """A checked submission: what to pass to the real ``sbatch`` and to the job."""

    #: Options for the real sbatch, canonical, without the ones the broker adds.
    options: List[str]
    #: Number of jobs this submission creates (array tasks counted).
    njobs: int
    job_name: str
    script: str
    script_args: List[str]
    output: str
    error: str
    input: str
    append: bool
    #: The script file as named on the command line ("" for --wrap and stdin).
    script_path: str
    #: Working directory in the box, or None for where sbatch was run.
    chdir: Optional[str]
    export: Optional[str]
    parsable: bool
    test_only: bool
    #: Whether sbatch returns only when the job has ended, with its exit code.
    wait: bool
    #: Job ids named in ``--dependency`` (the broker checks they are the user's).
    dependencies: List[str]
    warnings: List[str]
    is_array: bool


def on_the_host(command: str, global_only: bool = False) -> str:
    """How to change a setting, for a refusal: the command with its scope spelled out.

    Without a scope ``walls config`` writes to the folder it is run in, which
    is rarely the walled folder.
    """
    scope = "--global" if global_only else "--folder DIR (DIR: the walled folder; or --global for all folders)"
    return f"run on the host: walls config {command} {scope}. It takes effect in boxes started after that."


def _over(what: str, asked: str, key: str, limit: str) -> PolicyError:
    return PolicyError(
        f"walls: sbatch: the job asks for {what} {asked}, over the limit for jobs from a box "
        f"(slurm.{key} = {limit}; 'walls-limits' prints all limits). To raise it, "
        + on_the_host(f"set slurm.{key} VALUE"))


def parse_sbatch(args: Sequence[str]) -> SbatchCommand:
    """Parse an ``sbatch`` command line and say where its script comes from.

    Raises
    ------
    PolicyError
        For an option that is not allowed, or ``--wrap`` together with a
        script file.
    """
    options, ignored, positionals, first = parse_options("sbatch", args, SBATCH, stop_at_positional=True)
    opts = dict(options)
    if "wrap" in opts:
        if positionals:
            raise PolicyError("walls: sbatch: --wrap cannot be combined with a script file")
        return SbatchCommand(opts, ignored, "wrap")
    if positionals:
        return SbatchCommand(opts, ignored, "file", first, positionals[0], list(positionals[1:]))
    return SbatchCommand(opts, ignored, "stdin")


#: Most lines (submissions) one ``sbatch --group`` file may hold.
MAX_GROUP_LINES = 32
#: Most bytes the group file and the scripts its lines name may have together.
MAX_GROUP_BYTES = 2 * MAX_SCRIPT
#: What may not stand on a line of a group, or in the ``#SBATCH`` lines of its script.
GROUP_LINE_REFUSED = ("group", "wait", "test-only", "parsable")
_GROUP_REF = re.compile(r"%([0-9]{1,4})")


def parse_group(text: str) -> List[List[str]]:
    """Split the file of ``sbatch --group`` into the arguments of each submission.

    One ``sbatch`` command line per line, with or without the word
    ``sbatch`` in front; empty lines and lines that start with ``#`` are
    passed over.  Words are split as a shell does, and nothing else of a
    shell is done: no variables, no globbing, no line continuation.

    Raises
    ------
    PolicyError
        For a line that cannot be split, a file without a submission, or
        one with more than `MAX_GROUP_LINES`.
    """
    if len(text.encode("utf-8", "surrogateescape")) > MAX_SCRIPT or "\0" in text:
        raise PolicyError("walls: sbatch: the group file is too large or holds a NUL character")
    lines: List[List[str]] = []
    for raw in text.split("\n"):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        number = len(lines) + 1
        try:
            words = shlex.split(raw)
        except ValueError as exc:
            raise PolicyError(f"walls: sbatch: line {number} of the group cannot be read: {exc}") from exc
        if words and words[0] == "sbatch":
            words = words[1:]
        if not words:
            raise PolicyError(f"walls: sbatch: line {number} of the group names nothing to submit")
        lines.append(words)
        if len(lines) > MAX_GROUP_LINES:
            raise PolicyError(f"walls: sbatch: a group may hold at most {MAX_GROUP_LINES} submissions")
    if not lines:
        raise PolicyError("walls: sbatch: the group file holds no submission")
    return lines


def group_placeholder(line: int) -> str:
    """The stand-in job id for line *line* of a group, until that line has a real one."""
    return f"9999999{line:05d}"


def is_group_placeholder(job_id: str) -> bool:
    """Whether *job_id* (with or without an array task) has the form of a stand-in id."""
    return re.fullmatch(r"9999999[0-9]{5}", job_id.split("_")[0]) is not None


def group_refs(args: Sequence[str], line: int) -> Tuple[List[str], List[int]]:
    """Replace ``%N`` in the ``--dependency`` of a group's line by the stand-in id of line N.

    ``%N`` names the job of an earlier line of the same group (N counts the
    submissions from 1).  It is read only in the value of ``--dependency``
    or ``-d`` on the line itself, not in the ``#SBATCH`` lines of a script.

    Returns
    -------
    :
        ``(arguments, the lines named)``.  A stand-in id that is not of a
        line named here was written by the box itself, and the caller
        refuses it.

    Raises
    ------
    PolicyError
        If N is not the number of an earlier line.
    """
    named: List[int] = []

    def swap(value: str) -> str:
        def one(match: "re.Match[str]") -> str:
            n = int(match.group(1))
            if not 1 <= n < line:
                raise PolicyError(f"walls: sbatch: line {line} of the group: %{n} in --dependency does not "
                                  f"name an earlier line of the group")
            named.append(n)
            return group_placeholder(n)
        return _GROUP_REF.sub(one, value)

    long = SBATCH
    short = {o.short: o for o in SBATCH.values() if o.short}
    out: List[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--" or not arg.startswith("-") or arg == "-":
            out.extend(args[i - 1:])    # the script and its arguments: not sbatch's to read
            break
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            takes = name in long and long[name].arg == "yes"
            if name == "dependency" and eq:
                arg = "--dependency=" + swap(value)
        else:
            name, eq, value = arg[1:2], "=" if len(arg) > 2 else "", arg[2:]
            takes = name in short and short[name].arg == "yes"
            if name == "d" and eq:
                arg = "-d" + swap(value)
            name = "dependency" if name == "d" else name
        out.append(arg)
        if takes and not eq and i < len(args):
            out.append(swap(args[i]) if name == "dependency" else args[i])
            i += 1
    return out, named


def script_directives(script: str) -> List[str]:
    """Return the option words of the ``#SBATCH`` lines of *script*.

    As in Slurm, only lines before the first command count.  A word that
    starts with ``#`` begins a comment.
    """
    words: List[str] = []
    for line in script.split("\n")[1:]:
        if not line.strip():
            continue
        if not line.startswith("#"):
            break
        if line.startswith("#SBATCH") and (len(line) == 7 or line[7] in " \t"):
            try:
                toks = shlex.split(line[7:])
            except ValueError as exc:
                raise PolicyError(f"walls: sbatch: cannot read the line {line!r}: {exc}") from exc
            for tok in toks:
                if tok.startswith("#"):
                    break
                words.append(tok)
    return words


def plan_sbatch(cmd: SbatchCommand, script: Optional[str], limits: Limits) -> SbatchPlan:
    """Check a submission against *limits* and work out what to run.

    Parameters
    ----------
    cmd
        The parsed command line (see `parse_sbatch`).
    script
        The text of the script file or of standard input; None with
        ``--wrap``.
    limits
        The limits in force.

    Returns
    -------
    :
        The plan.  Its ``options`` always state the time limit, tasks, CPUs
        per task and memory, so that no cluster default can exceed a limit.

    Raises
    ------
    PolicyError
        If the script is not a batch script, an option in a ``#SBATCH`` line
        is not allowed, or the job is over a limit.
    """
    opts = dict(cmd.options)
    warnings = [f"walls: sbatch: {o} is ignored for jobs submitted from a box" for o in cmd.ignored]
    if cmd.source == "wrap":
        script = "#!/bin/sh\n# This script was created by sbatch --wrap.\n\n" + (opts.pop("wrap") or "") + "\n"
        default_name = "wrap"
    else:
        if script is None or not script.strip():
            raise PolicyError("sbatch: error: Batch script is empty!")
        if len(script.encode("utf-8", "surrogateescape")) > MAX_SCRIPT:
            raise PolicyError("sbatch: error: Batch script is too large")
        if "\0" in script:
            raise PolicyError("sbatch: error: The Slurm controller does not allow scripts that contain a NULL character '\\0'.")
        if not script.startswith("#!"):
            raise PolicyError(
                "sbatch: error: This does not look like a batch script.  The first\n"
                "sbatch: error: line must start with #! followed by the path to an interpreter.\n"
                "sbatch: error: For instance: #!/bin/sh")
        if "\r\n" in script:
            raise PolicyError("sbatch: error: Batch script contains DOS line breaks (\\r\\n)\n"
                              "sbatch: error: instead of expected UNIX line breaks (\\n).")
        in_script, ignored, extra, _ = parse_options("sbatch", script_directives(script), SBATCH)
        if extra:
            raise PolicyError(f"walls: sbatch: unexpected word {extra[0]!r} in a #SBATCH line")
        if any(n in ("wrap", "test-only", "parsable", "wait", "group") for n, _ in in_script):
            raise PolicyError("walls: sbatch: --wrap, --test-only, --parsable, --wait and --group cannot be "
                              "given in a #SBATCH line")
        warnings += [f"walls: sbatch: {o} (in the script) is ignored for jobs submitted from a box" for o in ignored]
        opts = {**dict(in_script), **opts}  # the command line wins
        default_name = cmd.script_path.rsplit("/", 1)[-1] if cmd.source == "file" else "sbatch"
        if not NAME_RE.fullmatch(default_name):
            default_name = "sbatch"

    # --- size of the job --------------------------------------------------
    minutes = int(opts["time"]) if "time" in opts else limits.max_time
    if minutes > limits.max_time:
        raise _over("a time limit of", format_time(minutes), "max_time", format_time(limits.max_time))
    cpus_per_task = int(opts.get("cpus-per-task") or 1)
    ntasks = opts.get("ntasks")
    per_node = opts.get("ntasks-per-node")
    if ntasks and per_node and ntasks != per_node:
        raise PolicyError("walls: sbatch: --ntasks and --ntasks-per-node differ, but a job from a box has one node")
    ntasks_n = int(ntasks or per_node or 1)
    cpus = ntasks_n * cpus_per_task
    if cpus > limits.max_cpus:
        raise _over("", f"{cpus} CPUs", "max_cpus", str(limits.max_cpus))
    if "mem" in opts and "mem-per-cpu" in opts:
        raise PolicyError("walls: sbatch: give --mem or --mem-per-cpu, not both")
    if "mem" in opts:
        mem = int(opts["mem"][:-1])
    elif "mem-per-cpu" in opts:
        mem = int(opts["mem-per-cpu"][:-1]) * cpus
    else:
        mem = min(limits.max_mem, 1024 * cpus)
    if mem > limits.max_mem:
        raise _over("", f"{format_mem(mem)} of memory", "max_mem", format_mem(limits.max_mem))
    njobs = 1
    if "array" in opts:
        njobs = parse_array(opts["array"] or "")
        if njobs > limits.max_array:
            raise _over("an array of", f"{njobs} tasks", "max_array", str(limits.max_array))

    # --- where it runs ----------------------------------------------------
    real = [f"--time={minutes}", f"--ntasks={ntasks_n}", f"--cpus-per-task={cpus_per_task}", f"--mem={mem}M"]
    if "partition" in opts:
        asked = (opts["partition"] or "").split(",")
        bad = [p for p in asked if p not in limits.partitions]
        if bad:
            allowed = ", ".join(limits.partitions) or "none; jobs go to the cluster's default partition"
            raise PolicyError(
                f"walls: sbatch: partition {bad[0]} is not allowed for jobs from a box (allowed: {allowed}). "
                "To allow it, " + on_the_host(f"add slurm.partitions {bad[0]}"))
        real.append(f"--partition={opts['partition']}")
    if "account" in opts and opts["account"] != limits.account:
        allowed = limits.account or "none set"
        raise PolicyError(
            f"walls: sbatch: account {opts['account']} is not the one set for jobs from a box ({allowed}). "
            "To use it, " + on_the_host(f"set slurm.account {opts['account']}"))
    if limits.account:
        real.append(f"--account={limits.account}")
    for name in ("array", "dependency", "constraint"):
        if name in opts:
            real.append(f"--{name}={opts[name]}")

    job_name = opts.get("job-name") or default_name
    is_array = "array" in opts
    output = opts.get("output") or ("slurm-%A_%a.out" if is_array else "slurm-%j.out")
    return SbatchPlan(
        options=real,
        njobs=njobs,
        job_name=job_name,
        script=script,
        script_args=list(cmd.script_args),
        script_path=cmd.script_path if cmd.source == "file" else "",
        output=output,
        error=opts.get("error") or output,
        input=opts.get("input") or "/dev/null",
        append=opts.get("open-mode") == "append",
        chdir=opts.get("chdir"),
        export=opts.get("export"),
        parsable="parsable" in opts,
        test_only="test-only" in opts,
        wait="wait" in opts,
        dependencies=dependency_ids(opts["dependency"] or "") if "dependency" in opts else [],
        warnings=warnings,
        is_array=is_array,
    )


# --------------------------------------------------------------------------
# Reading squeue
# --------------------------------------------------------------------------

#: The squeue format the broker uses to list jobs: id, state, comment.
JOBS_FORMAT = "%i|%T|%k"
#: Job states after which a job does not run again.
FINISHED_STATES = frozenset({
    "COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL",
    "DEADLINE", "PREEMPTED", "SPECIAL_EXIT", "REVOKED"})


def final_exit_code(sacct_text: str) -> Optional[int]:
    """The exit code of a finished job from ``sacct -n -P -X --format=state,exitcode``.

    As ``sbatch --wait`` does: the highest exit code of the job's tasks, and
    not zero for a job that did not complete.  None if there is no record
    yet or a task has not finished.
    """
    worst: Optional[int] = None
    for line in sacct_text.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 2 or not parts[0]:
            continue
        state = parts[0].split()[0]
        if state not in FINISHED_STATES:
            return None
        m = re.fullmatch(r"(\d+):(\d+)", parts[1])
        code = int(m.group(1)) or (128 + int(m.group(2)) if int(m.group(2)) else 0) if m else 0
        if state != "COMPLETED" and code == 0:
            code = 1
        worst = code if worst is None else max(worst, code)
    return None if worst is None else min(worst, 255)
#: Comment the broker puts on every job it submits, followed by the ledger number.
COMMENT_PREFIX = "walls:"
_COMMENT_RE = re.compile(r"walls:(\d{1,18})")


@dataclass(frozen=True)
class LiveJob:
    """One line of ``squeue`` output: a job or array task that is not finished."""

    job_id: str      # base job id, without array task
    tasks: int       # 1, or the number of pending tasks a line stands for
    state: str
    comment: str
    #: Whether the job is of the ledger that asked: its working folder is that
    #: ledger's folder for the number in the comment.  None until looked up
    #: (`parse_workdirs`); only True counts.  Another ledger of the same user
    #: (a second ``WALLS_HOME``) numbers its jobs from 1 as well.
    ours: Optional[bool] = None

    @property
    def number(self) -> Optional[int]:
        """The ledger number in the job's comment, or None for a job no broker submitted.

        The comment must be exactly the prefix and a number: nothing of it
        is ever used as a path.
        """
        m = _COMMENT_RE.fullmatch(self.comment)
        return int(m.group(1)) if m else None

    @property
    def from_box(self) -> bool:
        """Whether the broker submitted this job."""
        return self.number is not None


def parse_workdirs(text: str) -> Dict[str, str]:
    """The working folders of jobs, by base job id, from ``squeue --json``.

    The plain listing cannot carry them: a folder name is free text and
    could hold a line of its own.

    Raises
    ------
    PolicyError
        If the text is not what squeue writes.
    """
    try:
        records = json.loads(text)["jobs"]
        where: Dict[str, str] = {}
        for record in records:
            base = record.get("array_job_id")
            if isinstance(base, dict):      # newer Slurm: {"set": true, "number": N}
                base = base.get("number") if base.get("set", True) else 0
            job_id = base or record["job_id"]
            folder = record["current_working_directory"]
            if isinstance(job_id, bool) or not isinstance(job_id, int) or not isinstance(folder, str):
                raise PolicyError("cannot read squeue --json: a job without id or working folder")
            where[str(job_id)] = folder
        return where
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PolicyError(f"cannot read squeue --json ({exc!r})") from exc


def parse_jobs(text: str) -> List[LiveJob]:
    """Parse ``squeue -h -r -o '%i|%T|%k'`` output.

    A pending array that squeue shows on one line (``123_[0-9%2]``) counts
    as that many tasks.

    Raises
    ------
    PolicyError
        If a line cannot be read.  The caller must then refuse to submit:
        the count is what the job limit rests on.
    """
    jobs: List[LiveJob] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.strip().split("|", 2)
        if len(parts) != 3:
            raise PolicyError(f"cannot read squeue line {line!r}")
        raw, state, comment = parts
        m = re.fullmatch(r"(\d+)(?:\+\d+)?(?:_(\d+|\[([^\]]+)\]))?", raw)
        if not m:
            raise PolicyError(f"cannot read job id {raw!r} from squeue")
        tasks = 1
        if m.group(3):
            try:
                tasks = parse_array(m.group(3))
            except PolicyError as exc:
                raise PolicyError(f"cannot read job id {raw!r} from squeue") from exc
        jobs.append(LiveJob(m.group(1), tasks, state, comment))
    return jobs
