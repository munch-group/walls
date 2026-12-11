# Plan: controlled Slurm access from a walls box (v3, as built)

Status (2026-12-07): all phases in section 4 are built. Phase 1 is commit
`e5b0a63`; phases 2 and 3 and the fixes from the third review (section 8)
are in the working tree. What has and has not been run for real is in
`OPEN-ITEMS.md`.

History of this document: v1 was revised after a security review and an
engineering review (section 7 lists what changed). The file was then lost
with a node's scratch folder and rebuilt from the session transcript; a
third, adversarial review of the rebuilt text against the code found the
damage from that and a number of defects (section 8). This version has the
sections renumbered, the stale statements removed, and the design text
brought in line with the code. Where the code differs from what was first
planned, the text says "as built".

## 1. Goals

Let a program in a walls box (typically Claude Code) use `sbatch`, `squeue`,
`scancel`, `sinfo`, `sacct` and `scontrol show job`, under limits set in
the walls configuration, with no Claude Code settings involved.

- **G1. No wall escape through Slurm.** Whatever a box causes to run through
  Slurm runs inside a walls box with exactly the parent box's mounts. No
  host-side process (broker, sbatch, slurmstepd, the job wrapper) reads,
  writes, resolves or executes a path the box chose. The box's environment
  never enters a host process's environment; the only box-chosen strings
  that do are the job name, array spec and constraint, each checked against
  a pattern, which Slurm hands to the wrapper as `SLURM_*` variables.
- **G2. A job has no Slurm access of its own.** Its box has no broker socket
  and no munge socket. This is *not* "a job can never cause a submission":
  while a parent box is alive, a process in it can relay requests from a job
  (through the walled folder or the shared network) to the broker. Such
  relayed submissions are bounded by G3 and stop when the parent box exits.
- **G3. Limits the box cannot change or exceed**: live jobs, submissions per
  day, request rate, time, CPUs and memory per job, partition, account.
  Because of the relay in G2, G3 is the real control.

The limits are **per user, not per folder**: all boxes share one box home
(`~/.walls/home`, whose `.bashrc` every box sources), so a box of one folder
can plant code that runs in a box of another. Per-folder `slurm.*` settings
are a convenience, not a boundary between folders. This is documented.

Out of scope for the first version: `srun` (interactive or relayed),
`salloc`, GPUs/GRES, multi-node jobs, snakemake and other workflow managers
except gwf (3.7), anything needing cluster admins. A QOS with
`MaxSubmitJobsPerUser` etc. is documented as an optional hard backstop.

## 2. Facts established on this host (cn-1042, 2026-12-07)

Verified by running or reading:

- Slurm 25.11.6, `AuthType=auth/munge`, `AuthAltTypes=(null)` (no JWT, so
  slurmrestd is no route), munge on a path socket, `proctrack/cgroup`,
  `MinJobAge=30`, `InactiveLimit=0`, `MaxJobId=65000000`, `JobFileAppend=0`,
  partition `DefaultTime` 4 h.
- A unix socket in a folder bound read-only is connectable from a box started
  with the walls flags (`--userns --contain --pid --ipc`). `SO_PEERCRED`
  shows the real host uid.
- The launching pid lives on as Apptainer's `starter` for the box lifetime.
  Apptainer 1.5.5 tolerates a live child of the launching process.
- The `ubuntu` image has perl 5.40 with `IO::Socket::UNIX` and
  `MIME::Base64`, and `socat`; no `python3`, no `nc`.
- A bash+socat client took 40 s for a 9.6 MB response and lost output with
  socat's default timeout; a 10-line perl client took 0.12 s.
- `python -m walls` with the walled folder as cwd imports a `walls/` package
  planted there; `-I` prevents it.
- This session's `PATH` starts with `<walled folder>/.pixi/envs/default/bin`.
- `man sbatch`: `--export=NONE` implies `--get-user-env` (runs the login
  shell on the host); `--export=NIL` does not. `--time=0` means no limit;
  `--mem=0` means all memory of the node; without `-N`, `-n`/`-c` may span
  nodes.
- The site `cli_filter.lua` (client side) runs
  `io.popen("realpath " .. chdir)` when no account is given, and sets the
  account from a `/faststorage/project/<name>` chdir. It rejects `gpu*`
  partitions without `--gpus`/`--gres`. `job_submit.lua` is on the
  controller and unreadable; it may rewrite a job after submission.
- The site task prolog sets `TMPDIR=/tmp/$SLURM_JOB_ID`.
- `squeue -j <id of a finished job>` alone exits 1; `squeue -O Comment`
  shows the comment; `sacct -j <any id>` shows other users' jobs
  (`PrivateData=none`).
- walls: `config.merge` concatenates lists across levels; `prepare` rewrites
  `walls.bashrc` in the shared scratch folder at each launch; `--workdir`
  puts the box `/tmp` in that scratch folder (on NFS home); `check_writable`
  refused ancestors of `~/.walls` but not paths inside it (it now also
  refuses paths inside `~/.walls/slurm`, see 3.2).

What was only reasoned at this point (what a batch job sees, `flock` across
nodes, Kerberos) was settled later: see 2b and 2c.

## 2b. Phase 0 results (run for real, 2026-12-07)

Five submissions (two more were cancelled while pending and resubmitted
under `-A xy-drive`), 1 CPU, 1 GB, 5 minutes requested each, at most 4 live.
A stand-in for `job-run` started boxes from a stored argv on cn-1049,
cn-1057 and cn-1060 (submitted from cn-1042). The stand-in scripts were not kept.

Confirmed:

- **`--export=NIL`** gives the wrapper only Slurm's own variables: no
  `HOME`, `PATH` or `USER`. The wrapper must set them. `TMPDIR` is
  `/tmp/<jobid>` (node-local xfs, exists, 0700). `SLURM_SUBMIT_DIR` and
  `PBS_O_WORKDIR` show the cwd sbatch was run from, so the override is
  needed.
- **sbatch with a from-scratch environment** (`env -i` with `PATH`, `HOME`,
  `USER`, `LANG`) works from inside another job.
- **A box with its own process namespace starts in a batch step** (5
  processes visible), with `--workdir $TMPDIR`; `/tmp` in the box is
  node-local and private per job (two array tasks on one node did not see
  each other's files).
- **Exit code** 7 from the script became the job's exit code (`FAILED 7:0`).
- **`scancel` delivers SIGTERM to the script in the box**; its trap ran and
  wrote a file. Slurm's "CANCELLED" line went to the wrapper log only.
- **Array of 4**: `SLURM_ARRAY_*` reach the box through the allowlist;
  per-task wrapper logs with `%A_%a`; in-box output files written.
  `squeue -r -O JobArrayID,State,Comment` lists one line per task with the
  comment, so counting by comment works.
- **`flock` on the NFS4 home works across nodes**: while a job on cn-1060
  held the lock, a non-blocking attempt on cn-1042 was refused, and a
  blocking one got it the second the job released it.
- **The site filter** accepted a `--chdir` in the ledger; with no account
  the job went to the user's default account (`kmt`), where the queue wait
  was long. With `--account=xy-drive` jobs started within seconds. So
  `slurm.account` matters in practice on this cluster.
- **Environment file** sourced in the box (`MYVAR`, `GWF_EXEC_WORKFLOW_ROOT`)
  and a script whose first line is `#!<python> -m<module>` run from a
  read-only bind both work.
- **From a box**: no Slurm commands, no `/run/munge`, no `/etc/slurm`, the
  ledger is not visible, a write to the parent folder fails. The image has
  an ssh client; `ssh cn-1042` was refused (`publickey,keyboard-interactive`),
  and the box home has no `~/.ssh`. slurmctld's port is reachable over the
  shared network, as expected.

Found, to fold into the build:

- For a non-array job `%A_%a` in the wrapper log name is wrong; use `%j`
  there and `%A_%a` only for arrays. (Done.)
- The snapshot argv points at the shared scratch folder for the scaffold
  (empty parent folders) and the rcfile. `job-run` must replace the rcfile
  bind (done) and the scaffold must still exist when the job starts. As
  built: `job-run` creates the scaffold again at the stored path with
  `makedirs`; it is not copied to the ledger.
- The snapshot carries `TERM` from the interactive session; drop it. (Done:
  the job's box is built with `pass_env=False`.)
- The clock in the box is UTC (no time zone). Not changed: this holds for
  every walls box, not only a job's; recorded in OPEN-ITEMS.md.
- A cancelled job reports exit code `0:0` in `sacct`; state is what matters.

## 2c. Open issues resolved afterwards (2026-12-07)

- **Kerberos / kernel keyrings.** The cluster has no Kerberos realm
  configured, and ssh between nodes uses the key in the host `~/.ssh`,
  which a box does not have. But a general hole was found and fixed in
  walls itself: a box inherited the session keyring of the launching shell
  and could read keys in it and in a persistent keyring linked from it
  (where a `KEYRING:persistent` ticket cache lives). walls now joins a new,
  empty session keyring before starting a box (`fresh_session_keyring` in
  `launch.py`); checked end to end against walls 0.3.1. `job-run` must do
  the same.
- **gwf versions.** The Slurm commands and options are identical in gwf
  2.1.1 and master (3.0.0, the current conda release). gwf 1.x (PyPI) is
  old and not supported by this plan.
- **Abstract sockets.** None belongs to Slurm or munge (both use path
  sockets under `/var/spool/slurmd` and `/run/munge`). The 64 abstract
  sockets on the node have random names and owners that cannot be seen
  without root; recorded in OPEN-ITEMS.md under the shared network.
- **Account.** Settled: `slurm.account` stays optional, but when it is
  empty walls says so at launch, since on this cluster the default account
  queues for a long time.

Still open: the read-back check against the controller's `job_submit.lua`.

## 3. Design

### 3.1 Components

1. **Broker**: threads inside the walls process, which now stays alive as the
   parent of Apptainer (`src/walls/broker.py`).
2. **Policy**: pure functions (`src/walls/slurm.py`): one option table per
   command, parsers, limit checks, argv builders.
3. **Shim**: one perl script in the box, installed as `sbatch squeue scancel
   sinfo sacct scontrol walls-job-log`, plus stubs for `srun` and `salloc`
   that say they are not available and suggest `sbatch --wait --wrap`
   (`src/walls/shim.py`).
4. **Job runner**: hidden subcommand `walls job-run SPECDIR`, run by the job.
5. **Ledger**: `~/.walls/slurm/jobs/<n>/` (per user), one folder per
   submission.

### 3.2 walls as parent

`launch.execute` does not `execvp`. It starts Apptainer with `subprocess`
in the same foreground process group, ignores SIGINT/SIGQUIT (the terminal
delivers them to the box), returns Apptainer's exit code, and cleans up in
`finally`. As built since 2026-12-07 this holds for every box, with or
without Slurm access (`launch.supervise`): on SIGTERM or SIGHUP walls
signals every process in the box (the signal, and a hang-up, which is what
ends an interactive shell) and kills what is left after five seconds.
Forwarding the signal to Apptainer alone, as first built, left an
interactive box running.

- The socket is in a 0700 run folder on node-local storage (`$TMPDIR`, else
  `/tmp`). As built it is bound by its path (the path is short, so the
  `/proc/self/fd` detour was not needed). The launch is refused if that
  folder lies inside a mount of the box: the socket would then be reachable
  from a job's box on the same node.
- At step end Slurm kills the cgroup with SIGKILL, so cleanup cannot be
  relied on, and no state that matters lives only in the broker (see 3.5,
  counting). Not built: a sweep of stale `walls-slurm-*` run folders; under
  a job they are in the job's `$TMPDIR`, which Slurm removes.
- At most 8 concurrent connections, a read timeout, 8 MiB per request.
- Every program the broker or the job runner starts is an **absolute path
  fixed at launch**. The Slurm commands come from `slurm.bin_dir`
  (`/usr/bin`, global setting only), never from `PATH`. As built, Apptainer
  is still found the way walls finds it otherwise (`apptainer.binary` or
  `PATH`) and Python is the one walls runs under; both are then checked as
  below, which is what makes a `PATH` entry in the walled folder harmless
  here.
- **Enabling is refused** if any of these lies inside a place a box can
  write on the host (the walled folder, a read-write mount, the box home,
  the boxes' scratch folders), or if a read-write mount lies inside the
  folder walls is installed in: the Python interpreter, the walls package,
  the Slurm binaries, Apptainer, the image. Also if a mount covers
  `/run/munge`, or if the ledger path has characters outside
  `[A-Za-z0-9._/+-]` (it is passed as `--chdir`, which the site filter hands
  to a shell). `check_writable` refuses mounts inside `~/.walls/slurm`.
  Known gaps are listed in section 8.
- Subprocess environment built from scratch: `PATH=/usr/bin:/bin`, `HOME`,
  `USER`, `LANG`, `TZ`. Nothing from the enclosing job.

### 3.3 What the box sees

`--bind <run folder>:/walls/slurm/run:ro` and
`--bind <shim folder>:/walls/slurm/bin:ro`; the rcfile prepends
`/walls/slurm/bin` to `PATH`. If the image lacks perl with the two modules,
the launch is refused (checked once per image, remembered in the cache).
`walls --dry-run` shows the binds and says a broker would run.

### 3.4 Protocol (two steps)

Line based, values base64. The shim does not know any option grammar.

1. Client sends `cmd`, in-box `cwd`, each `arg`, and for `sbatch` its
   environment (`export -p` equivalent), then `end`.
2. The broker parses the arguments with its own table and answers
   `want file <arg index>`, `want stdin`, or nothing.
3. The client sends the script text (cap 4 MiB) if asked.
4. The broker answers `o`/`e` chunks and finally `x <exit code>`.

The client reads the script; the broker never opens, stats or resolves a
path named by the box. The shim does no validation that matters: an attacker
writes its own client.

### 3.5 Policy

(Later work, `LIMITS-PLAN.md`: the two counts are kept per walled folder
under a cap for the user, refusals carry a kind a program can read, an
`sbatch` that times out is settled through a claim file, and a box can read
its limits with `walls-limits`.)

One table per command (the letters differ between commands). Each option is
**allow** (with a per-value regex and canonical form), **ignore with a
warning on stderr**, or **refuse by name**. Unknown options are refused. The
broker builds the real argv from canonical values, long options only.

Invariants, each with a test:

- The real `--chdir`, `--output`, `--error`, `--input`, `--export`,
  `--comment` and the script are broker constants.
- No box string reaches the real argv except through a per-option check
  of the whole string.
- No host-side `open`/`stat`/`realpath` on a box-supplied path.
- Box-supplied environment exists only in a file sourced inside the job's
  box.

**sbatch**

- Allow: `--job-name` (`[A-Za-z0-9._+-]`), `--time`, `--cpus-per-task`,
  `--ntasks` (and `--ntasks-per-node` as the same thing, since there is one
  node), `--mem`, `--mem-per-cpu`, `--partition`, `--account`, `--array`,
  `--dependency` (`after|afterok|afterany|afternotok|aftercorr` with ids of
  the user's live jobs or of jobs submitted from a box, see 3.7), `--output`, `--error`, `--input`, `--open-mode`,
  `--chdir` (lexical only; the `cd` happens in the job's box), `--export`
  (`ALL`, `NONE`, `NAME=value`; applied in the box), `--parsable`, `--wrap`,
  `--wait`, `--test-only`, `--constraint` (names with `&|` only).
- Ignore with warning: `--mail-type`, `--mail-user`, `--comment`,
  `--get-user-env`. Accepted silently: `--nodes=1` (the broker sets it
  anyway), `--quiet`, `--verbose`.
- Refuse: everything else, including `--nodes` other than 1, `--exclusive`,
  `--gres`/`--gpus`, `--qos`, `--begin`, `--hold`, `--requeue`, `--signal`,
  `--uid`, `--gid`, `--container*`, `--bcast`, `--propagate`, `--clusters`,
  `--reservation`, `--nodelist`, hetjob `:` syntax.
- `#SBATCH` lines are parsed by the same table with Slurm's rules (leading
  comment block only; command line wins). Missing `#!` or CRLF is reported
  at submit, as sbatch does.
- Values are parsed to numbers: `0`, negatives, `UNLIMITED`/`INFINITE` are
  refused for time and memory. Array tasks are counted from the parsed set.
- The real command always carries explicit `--nodes=1`, `--time` (the
  request, or `slurm.max_time` if absent; this replaces the partition
  default and is documented), `--cpus-per-task`, `--ntasks`, `--mem` (a
  `--mem-per-cpu` request is converted), `--job-name` (script basename, `wrap`, or `sbatch`),
  `--parsable`, and `--account` when `slurm.account` is set.

**Limits and counting**

- Per job: time <= `max_time`, `ntasks * cpus_per_task` <= `max_cpus`, total
  memory <= `max_mem`, array size <= `max_array`, partition in
  `slurm.partitions` (empty: cluster default only).
- Live jobs are counted **from Slurm**, not from the ledger:
  `squeue --me --noheader --array --format=%i|%T|%k`, filtered on the
  broker's comment `walls:<n>`. A failed or unparsable squeue refuses the
  submission. `SLURM_BITSTR_LEN=0` is set so that a pending array's tasks
  are printed in full.
- Count, submit and ledger write happen under one exclusive `flock` on
  `~/.walls/slurm/lock` (per user, so two boxes cannot race). The lock is
  not held during `--wait`.
- `slurm.max_submissions_per_day` (a counter file under the same lock; a
  counter that cannot be read refuses) and a token bucket per broker
  (1 request/s, burst 10) bound churn and RPC load. The bucket delays, it
  does not refuse (3.7). Not built: caching of squeue results. The counter
  counts submissions, not array tasks, and not `--test-only` runs.
- After submission the broker reads the job back
  (`squeue --jobs=<id> --format=%l|%C|%D|%m`: time, CPUs, nodes, memory) and
  cancels it if the controller's `job_submit.lua` pushed it over a limit.
  A job that cannot be read back passes: the check is a second line, not
  the limit itself.
- The limits are a snapshot of the folder's settings when the box starts.

**sbatch --wait**: the broker submits without `--wait`, sends the job id at
once, and then looks at the job every 5 to 30 seconds (`squeue`, then
`sacct` for the exit code) outside the lock and without holding one of the
8 connections. If the waiting command goes away, or sends anything, the
broker stops looking and the job runs on, as with Slurm's own `--wait`.

**scancel**: only ids of live walls jobs of this user (comment checked
through squeue, which also covers job id reuse); `--signal` (TERM, INT,
KILL, and as built also USR1, USR2, CONT, STOP), `--quiet`, `--verbose`,
`--batch`, `--full`. No `-u`, `-n`, `-p`, `-A`, no id-less form.

**squeue**: forced to the user's own jobs (`--me`), read only (see 3.7).
Formatting options allowed; `--iterate`, `-M`, `--federation` refused.

**sinfo**: read only; formatting, `-p`, `-N`, `-s`, `-l`; no `--iterate`.

**sacct**: `--user <user>` forced (see 3.7); `-f/--file`, `-a`, `-u` for
another user, `-A`, `-M` refused.

**scontrol**: only `scontrol [--details] show job ID`, and only for jobs in
the ledger whose record names the user. In the output, `Command`, `WorkDir`,
`StdOut`, `StdErr` and `StdIn` are rewritten from the spec, since the real
values are wrapper and ledger paths, and `SubmitLine` is left out.

### 3.6 How a job runs

At box launch walls stores a **snapshot**: the final Apptainer argv without
the command tail (so the resolved bind list, image and flags) and the rcfile
text. On `sbatch`, under the lock, the broker:

1. `mkdir ~/.walls/slurm/jobs/<n>` (numbers are never used again) and writes there: the
   script (0500), an immutable rcfile, the environment file from the client,
   and `spec.json` (version, snapshot argv, in-box cwd, script arguments,
   output/error/input patterns, open mode).
2. Runs, with absolute paths throughout:

       sbatch --parsable --export=NIL --chdir ~/.walls/slurm/jobs/<n>
              --output wrapper-%j.log --error wrapper-%j.log
              --comment walls:<n> --nodes=1 <canonical options>
              ~/.walls/slurm/wrapper-<hash>.sh ~/.walls/slurm/jobs/<n>

   (`wrapper-%A_%a.log` for an array.) The wrapper is one static file per
   walls installation, named by a hash of its text: it sets `HOME`, `USER`,
   `PATH=/usr/bin:/bin` (and `WALLS_HOME` if that was set) itself and runs
   `exec <python as walls was started> -I -c '<put the folder walls is
   installed in on sys.path; run walls>' job-run "$1"`. `-I` keeps the
   current folder, `PYTHON*` variables and the user site folder out.
3. Prints sbatch's usual line, plus on stderr where the wrapper log is
   (`walls-job-log <id>`).

`walls job-run` reads only `spec.json` (no config, no `PATH` scan, no alias
or prompt capture) and `exec`s Apptainer with the snapshot argv, changed in
exactly these ways:

- no broker socket and no shims; instead stubs for all the Slurm commands
  that print "Slurm is not available inside a job submitted from a box";
- always `--pid --ipc` (fails if the node refuses, never weaker);
- `--workdir` is the job's node-local `$TMPDIR` (a fresh private folder
  where a site sets none), and `TMPDIR=/tmp` in the box, so jobs do not
  share a `/tmp` on NFS;
- the per-job rcfile, script and environment file bound read-only;
- an allowlist of `SLURM_*` variables passed in (`SLURM_JOB_ID`,
  `SLURM_JOB_NAME`, `SLURM_ARRAY_*`, `SLURM_CPUS_*`, `SLURM_MEM_*`,
  `SLURM_NTASKS`, node lists), with `SLURM_SUBMIT_DIR` set to the client's
  in-box cwd (`PBS_O_WORKDIR` is not set);
- inside the box: `cd` to the requested directory and open the output files
  (`2>&1` when error equals output; patterns `%j %J %A %a %x %u %N %%` with
  padding; truncate, or append with `--open-mode=append`), and only then
  source the box's rcfile and the environment file (per `--export`) and
  `exec` the script. Files are opened in the box, so a symlink to a host
  file cannot be followed out. The order matters: until the output files
  are open, the process's stdout and stderr are the wrapper log in the
  ledger, and nothing of the box may run while it holds them.

Slurm's own messages (time limit, OOM kill) go to the wrapper log in the
ledger, not to `slurm-<id>.out`. `walls-job-log <id>` returns that log, size
capped and with control characters stripped.

Assumption: `~/.walls`, walls and its Python are at the same paths on all
nodes. `module load` does not work in a box; documented.

### 3.7 gwf

Read from the gwf source (`gwforg/gwf`, master, `backends/slurm.py`,
`backends/utils.py`, `executors.py`) on 2026-12-07; not run. gwf 1.x
(the version on PyPI) was not read.

What gwf runs, and what the broker must therefore do:

| gwf call | Requirement |
|---|---|
| `sbatch --parsable [--dependency=afterok:ID:ID...] [slurm_args]`, script on stdin, environment = its own plus `GWF_EXEC_WORKFLOW_ROOT` | stdout must be exactly the job id; the submitting environment must reach the job (3.4, 3.6) |
| `#SBATCH` lines: `--job-name=`, `-c N`, `--mem=`, `-t`, `-p` (may be a comma list), `-A`, `-C`, `-N`, `--mail-type=`, `--mail-user=`, `--qos=`, `--gres=`, `--output=`, `--error=` (absolute paths under `.gwf/logs`, or `/dev/null`) | short options with a space in `#SBATCH` lines; comma list for `-p`; mail ignored |
| script starts with `#!<gwf's python> -mgwf.exec` | that Python must be at the same path in the job's box (true when the environment is in the walled folder or on a mounted host path, since the mounts are a snapshot) |
| `squeue --noheader --format=%i;%t --all` | accept `--all`; exact format passthrough |
| `sacct --noheader --parsable2 --format=jobid,state --allocations --jobs <up to 1024 ids>` | `sacct` is needed from the start |
| `scancel --verbose ID` | accept `--verbose` |
| backend detection: `sbatch` and `sinfo` on `PATH` | shims satisfy it |

gwf treats any stderr containing `error:` as a failure, also with exit code
0. So broker warnings (ignored options, hints) never contain `error:`, and
nothing extra is printed on stdout with `--parsable`.

Changes this forces elsewhere in the plan:

- **Reads cover all of the user's own jobs, not only box-submitted ones.**
  `.gwf/` may track jobs submitted outside a box. If `squeue`/`sacct` hid
  them, gwf would take running targets for unsubmitted and submit them
  again. So `squeue` is forced to `--me` and `sacct` gets `--user <user>`
  added to whatever ids were asked for (ids of other users give no rows, as
  gwf expects for unknown jobs). `scancel` stays limited to box-submitted
  jobs; cancelling an outside job is refused with a message.
- `--dependency` may name any live job of the user, or a job submitted from
  a box that has already ended (it only delays a job, and gwf may name a
  target that finished a moment ago).
- The rate limit **delays** requests instead of refusing them: `gwf run`
  submits one target after another.
- A refusal for a limit says which limit and how to raise it
  (`walls config set slurm.max_jobs N`), since gwf shows sbatch's stderr.
  gwf stops at the first refused target; the ones already submitted stay,
  and a later `gwf run` submits the rest.
- gwf's own defaults are 1 core, 1 GB and **1 hour** per target, and a
  workflow has as many live jobs as it has runnable targets. With the
  defaults in 3.8 every default target is refused for its time. A folder
  with a gwf workflow needs its limits raised deliberately
  (`max_time`, `max_jobs`, `max_submissions_per_day`).
- `--qos` and `--gres` stay refused in the first version: a workflow using
  them does not work from a box yet.

Tests: the exact command lines and `#SBATCH` block above as fixtures for the
policy tests (done). Acceptance test on the cluster, run on 2026-12-07 with
gwf 3.0.0: a three-target workflow with one dependency, `gwf run`,
`gwf status`, `gwf cancel`, logs under `.gwf/logs`; all worked (details in
OPEN-ITEMS.md).

### 3.8 Configuration

    [slurm]
    enabled = false
    max_jobs = 4                   # live jobs of this user from boxes, array tasks counted
    max_submissions_per_day = 20
    max_time = "00:15:00"
    max_cpus = 1                   # per job
    max_mem = "1G"                 # per job (the cluster's default per CPU)
    max_array = 4
    partitions = []                # empty: cluster default only
    account = ""                   # passed as --account when set
    bin_dir = "/usr/bin"           # where the Slurm commands are (global only)
    keep_days = 14                 # how long a job's record is kept (global only)

The defaults are sized to the phase 0 experiments with a little headroom
(measured: a box starts in 1.5 s with about 42 MB resident; the experiments
need at most 4 live jobs, about 10 submissions, 1 CPU, under 5 minutes
each). Real work needs the user to raise them, globally or per folder.

`config.py` gets an int type. `slurm.partitions` at folder level replaces
the global list instead of extending it. `walls --slurm/--no-slurm`
overrides `enabled` for one launch.

Host-side commands for the user: `walls slurm jobs` (ledger with live
state), `walls slurm log` (every request, accepted or refused; arguments
are cut to 200 characters and 40 per request, and shown without control
characters), `walls slurm prune` (also run at broker start: records of jobs
submitted more than `keep_days` ago and no longer live; folders of failed
submissions after a day). `broker.log` is moved aside at 1 MB, one old copy
kept, whenever it is written. `walls doctor` has a line for Slurm access.

## 4. Phases

All four are done.

0. **By hand on the cluster, before any broker code**: a hand-written wrapper
   and `spec.json`, a minimal `job-run`, a box on another node. Check: the
   environment under `--export=NIL`; `$TMPDIR` as workdir; private pid
   namespace in a batch step; exit code and SIGTERM reaching the script; an
   array of 4; output files; `flock` across nodes; the cli_filter with the
   ledger as `--chdir`; that a box cannot reach Slurm (and `klist`/`ssh`
   from a box).
1. Policy module and int config type (unit tests). Parent-process launch,
   broker, perl shim, two-step protocol, `sbatch`, `scancel`, `squeue`, `sacct`,
   `sinfo`, `walls-job-log`, snapshot, ledger, enable-time checks.
2. `scontrol show job` with rewritten fields, `sbatch --wait`,
   `walls slurm jobs/log/prune`, the `walls doctor` line.
3. Docs (`_README.md`, `docs/pages`, CLI help) and an OPEN-ITEMS entry for
   everything not run for real. (`CHANGELOG.md` is empty in this repo and
   written by the release script, so no entry was added by hand.)

Later, if wanted: relayed `srun`, GPUs (`--nv`, `CUDA_VISIBLE_DEVICES`),
workflow managers.

## 5. Tests

- Policy, table driven, with hostile input: unknown and abbreviated options,
  `--opt=value` and `--opt value`, bundled short options, `--`, `#SBATCH`
  after the first command, newlines and NUL in values, `0`/`UNLIMITED`,
  array forms, hetjob `:`, boundary values. One test per invariant in 3.5.
- Broker against fake Slurm commands that record their argv: malformed and
  oversized requests, connection cap, rate limit, lock, squeue failure
  refuses, read-back cancel.
- Shim against the test broker (skipped without perl).
- `job-run`: argv built from a spec; its own environment unchanged by the
  box's environment file; planted `walls/` package in cwd not imported.
- Launch: enable-time refusals; exit code and signals with walls as parent;
  nothing changes when `slurm.enabled` is off.

The tests the third review found missing (connection cap, rate limit, the
lock, exit code and signals with walls as the parent of the box, nothing
changing without Slurm access) have been written. What was run against real
Slurm, and what cannot be, is listed in OPEN-ITEMS.md.

## 6. Decisions taken

1. Phase 0 was run with the user's go-ahead. Real jobs are submitted only
   with the user's go-ahead each time, under `--account=xy-drive`.
2. Settled by gwf: `squeue` and `sacct` show all of the user's own jobs
   (read only). Cancelling stays limited to box-submitted jobs.
3. Default limits as in 3.8 (lowered to what phase 0 needs, plus headroom).
4. gwf is in scope (3.7). snakemake is not.

## 7. What changed from v1

From the security review:

- `python -m walls` in the walled folder ran box code on the host: now `-I`,
  a broker-owned `--chdir`, absolute paths, enable-time refusals.
- G2 restated (relay through the parent box is possible); G3 strengthened:
  counting from Slurm, lock, rate limit, daily cap, special values refused,
  read-back after submit.
- Job mounts come from a snapshot instead of being recomputed.
- No host-side resolution of box paths; environment only inside the box.
- Per-command option tables; `sacct --file`, `--iterate` etc. refused.
- Limits are per user; `check_writable` covers paths inside `~/.walls/slurm`.

From the engineering review:

- `--export=NIL` instead of `NONE`; wrapper sets its own environment.
- Two-step protocol; perl client instead of bash+socat.
- walls stays the parent instead of a detached daemon.
- Per-job rcfile and node-local `/tmp`; `SLURM_SUBMIT_DIR` fixed; explicit
  job name; always one node.
- Ignore-with-warning class for common harmless options.
- Phase 0 added; `srun`, GPUs, `max_nodes`, `qos`, `--begin`, `--hold`,
  `--requeue`, `show_all_jobs`, per-job wrappers cut.

## 8. Third review (adversarial, of the rebuilt plan against the code)

Run on 2026-12-07 by an independent reviewer with read-only access. It found
no way from a box to code running outside a box and no way past the per-job
time, CPU and memory checks at submission. It did find the following.

Fixed, each with a unit test:

- **`broker.log` could be filled without bound**: every argument of every
  request was logged whole. Arguments are now cut, and the log is moved
  aside when it is written, not only at broker start.
- **`sbatch --wait` got past the rate limit**: a waiting client that sent a
  byte made the broker call `squeue` without pause. A waiting client that
  sends anything now counts as gone.
- **A job's box could keep the wrapper log open and write to it without
  bound**, through the box's own `.bashrc`, which ran before the output
  files were opened. The output files are now opened first (3.6).
  `walls-job-log` reads only the end of a log instead of the whole file.
- **Host-side viewers printed box text raw** (`walls slurm log`, `walls
  slurm jobs`): control characters are now replaced, in the log and when
  printing.
- **Bytes that are not UTF-8** in a script or variable broke the submission
  and left the job folder behind. They are now written as they came, and a
  failed write removes the folder.
- **Whole-string checks**: `$` in the patterns let a trailing newline
  through (job name, job ids). All use `fullmatch` now, and arguments other
  than options are checked for line breaks.
- **Read-back** also covers memory; a failed cancel is reported as such.
- **`check_safe`** also covers the box home and scratch folders, a
  read-write mount inside the walls installation, and a run folder inside a
  mount.
- **Daily counter** refuses when it cannot be read (it counted from zero).
- **`sbatch` that times out** may have submitted: the job folder is kept
  and job numbers are never reused, so such a job cannot run a later
  submission's script.
- **`--wait`** no longer gives up while Slurm does not answer or while the
  accounting record says the job is not finished.
- **Dependencies** on a box job that has just ended are accepted.
- **`WALLS_HOME`** is passed to the job (every job failed with it set), and
  the wrapper runs the Python walls was started with, not its real path (a
  virtual environment lost its packages).
- **Without `TMPDIR`** a job used fixed names in `/tmp`; it now makes a
  private folder.
- **squeue lines the broker could not read** (heterogeneous job ids, long
  pending arrays cut short) blocked all submissions; both are read now.
- **Prune** reads the live jobs under the lock; `walls-job-log 12_1` no
  longer also returns task 10.

Not fixed, recorded in OPEN-ITEMS.md:

- `check_safe` gaps: a read-write mount next to (not inside) the walls
  installation, such as `<env>/lib` when Python is `<env>/bin/python`; the
  folder that holds walls' dependencies when it is not the one walls is in;
  a munge or `auth/slurm` socket at another path than `/run/munge`; the
  launch that is checked is built again for use, so a mount source swapped
  for a symlink in between is not rechecked.
- The read-back check passes a job it cannot read. On a front end, where
  the box can signal host processes, the box can make that happen.
- The per-user lock had no timeout. It has one now (`LOCK_WAIT` in
  `src/walls/broker.py`): a submission waits for the lock for at most 420
  seconds (7 minutes: three command timeouts of 120 seconds and 60 more)
  and is then refused (`later`) with the host and process number of the
  holder. What is left: on a front end a box can stop the walls process
  that holds the lock, and so delay other boxes' submissions by that wait.
- The environment a box submits with is kept in plain text in the job's
  record for `keep_days`, secrets in it included.
- Large `sacct` queries and `--json` output are allowed and held in memory.
- A connection that sends a byte now and then can hold one of the 8 slots.
- Host `PATH` folders in the snapshot must exist on the compute node.
- The broker's Slurm commands run with the fresh, empty session keyring; a
  site that needs credentials from the keyring to submit would lose them.
- Outside this plan, same class as the `python -m walls` finding: a plain
  `walls` launch (no Slurm access) ran the first `apptainer` on `PATH`
  without any check, and a `PATH` can start with a folder inside the walled
  folder. Fixed afterwards in `find_apptainer`: a runtime in a place a box
  can write to is never used. The wider point, that the host shell runs
  whatever a box puts into a `PATH` folder it can write, is in
  OPEN-ITEMS.md; walls cannot prevent it.
