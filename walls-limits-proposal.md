# walls proposal: Slurm limits that explain themselves to a box

Proposal, 2026-12-10, written for the user (walls author). Facts about walls
were read from the installed v0.3.3 package
(`~/.pixi/envs/walls/lib/python3.15/site-packages/walls`, mounted read-only in
the box; file:line given), with the user's permission. Nothing was run
against walls except ordinary submissions. Points not verified are marked
**to verify**.

Goal (user, 2026-12-10): walls itself should make submitting from a box safe
and self-explaining, so that no user has to give Claude (or any other
program in a box) rules about limits.

## 1. The problem

A program in a box today learns a limit only when a submission is refused,
and has to know conventions walls does not state:

- **The limits are not visible.** The box clients are `sbatch squeue
  scancel sacct sinfo scontrol walls-job-log` (`shim.py:21`; the broker
  serves the six Slurm tools, `broker.py:60`). The one-line summary of the
  limits exists only in `walls doctor` on the host (`broker.py:1002-1030`,
  called from `provision.py:315`). The defaults, when nothing is set, are
  4 jobs, 1 CPU, 1 GB (`slurm.py:755-759`); in the phasic session the first
  4-CPU job was refused for that reason.
- **Usage is not visible.** Live jobs from boxes are counted from
  `squeue --me` (`broker.py:597-616`, `:671-673`), today's submissions from
  `~/.walls/slurm/submissions.json` (`broker.py:799-814`). A box sees
  neither number.
- **Refusals are text only.** Every refusal is replied with exit code 1
  and the message (`broker.py:501-503`), the same code Slurm's own failures
  give; "wait for jobs to finish" (`max_jobs`), "come back
  tomorrow" (`max_submissions_per_day`) and "this request can never fit"
  (`max_cpus`, `max_mem`, `max_time`, a refused option) look the same to a
  program.
- **`--test-only` skips the count checks.** It returns before the locked
  block that checks `max_jobs` and the daily count (`broker.py:665-668`
  versus `:670-683`), so it cannot say whether a submission would be
  accepted.
- **Related submissions can be half accepted.** A gate is two arrays
  (baseline and candidate). If the second is refused, the first runs alone
  and its cost is wasted unless the caller cancels it.
- **A timeout leaves the caller guessing.** When Slurm's `sbatch` times
  out, walls returns "it is not known whether the job was submitted; look
  with squeue before submitting it again" (`broker.py:719-723`). The caller
  has to check, or the job may run twice.
- **Counts are per user, limits per folder.** A folder's limits come from
  merging defaults, the global table and the folder's table
  (`config.py:337-361`), but both counts are user-wide: one
  `submissions.json`, and every live job whose comment starts with
  `walls:` (`slurm.py:1042`, `:1055-1057`). So another folder's activity
  uses up this folder's allowance, and a folder with lower limits can be
  blocked entirely by another.

What already works and should stay: refusals happen before anything is
created (the checks run before `_new_job_dir`, `broker.py:670-691`), a
refused submission is not counted (the count is incremented only after
Slurm accepted the job, `broker.py:727`), the message names the setting to
raise, and the limits are set only on the host and read once at box start.

## 2. The proposal

Five parts, in order of value. Parts 1 and 2 give most of the benefit.

### Part 1. `walls-limits`: a read-only report in the box

A new box client next to the others (`shim.py:21`), answered by the broker
from what it already has. Output: `key=value` lines, plain numbers in fixed
units, one key per line, so a shell script can read it:

    scope=folder
    max_jobs=16
    live_jobs=5
    jobs_left=11
    max_submissions_per_day=100
    submissions_today=12
    submissions_left=88
    max_array=16
    max_time_s=7200
    max_cpus=8
    max_mem_mb=65536
    account=xy-drive
    partitions=
    user_max_jobs=32
    user_live_jobs=9
    user_jobs_left=23
    user_max_submissions_per_day=200
    user_submissions_today=40
    user_submissions_left=160
    day_ends=2026-12-11T00:00:00+01:00

- Read-only: it changes nothing and needs no lock beyond what reading the
  counter needs. It is rate-limited like the other requests.
- The `user_*` keys appear only when user-wide caps exist (part 5).
- It shows derived numbers only, never the configuration file, so the rule
  "nothing is read from inside a walled folder" (`config.py:1-9`) and the
  box's view (no `~/.walls` in a box) do not change.
- `day_ends` says when the daily count resets (the broker uses
  `datetime.date.today()`, the host's local date, `broker.py:813`; **to
  verify** that the counter resets at local midnight).

This replaces an earlier idea of fixed environment variables: the limits
alone could be variables (they are read once at box start), but usage
changes during a session, so one command that reports both is simpler.

### Part 2. Refusals a program can classify

A fixed exit code and a stable first word per kind of refusal:

| kind | when | suggested exit code | message starts with |
|---|---|---|---|
| later | `max_jobs` reached (clears as jobs end) | 75 (`EX_TEMPFAIL`) | `walls: refused (later):` |
| tomorrow | daily count reached | 76 | `walls: refused (tomorrow):` |
| never | over `max_cpus`, `max_mem`, `max_time`, `max_array`, a partition or account not allowed, a refused option | 77 | `walls: refused (never):` |

The rest of the message stays as today (it names the setting to raise).
Exit codes 75-77 do not collide with Slurm's own `sbatch` failures (1) or
with the broker's other errors (**to verify** against every code the shim
can return).

### Part 3. `--test-only` checks everything

`sbatch --test-only` runs the count checks as well, under the same lock,
and returns the same exit codes as part 2 without submitting or counting.
Combined with part 4, one call answers "would all of these fit right
now?". A race with another box between the test and the submission stays
possible; part 4 removes it where it matters.

### Part 4. All-or-nothing groups

A way to submit several jobs as one request, for example:

    sbatch --group FILE

where `FILE` holds one sbatch command line per line (each with its own
options and `--wrap` or script). The broker:

1. takes its lock once (`broker.py:567`);
2. checks the combined job and submission counts against the limits
   (and per-job limits for every line) before submitting anything;
3. submits the lines in order;
4. if Slurm rejects any line, cancels the ones already submitted (it
   already cancels a job whose read-back fails, `broker.py:729-732`) and
   returns one refusal;
5. counts the group as one submission per line (or as one, like an array:
   the user's choice), and prints one job id per line.

`--test-only --group FILE` (part 3) checks the whole group.

### Part 5. Settle timeouts inside the broker

Every box job already carries a unique comment, `walls:<number>`
(`broker.py:714`), and has a ledger folder before Slurm is called. When
`sbatch` times out (`broker.py:719-723`), the broker looks for that
comment with `squeue --me` (and `sacct`, for a job that already ended)
before answering, and returns either the job id or a clean failure. Only
if Slurm itself cannot be reached does the caller get "unknown", with a
distinct exit code (for example 74).

### Counting per folder, plus user-wide caps

- Put the folder in the job comment, for example
  `walls:<number>:<folder-key>` (a short hash of the walled folder's real
  path), so `squeue --me` alone gives per-folder live counts.
- Keep the daily count per folder in `submissions.json`
  (`{"date": ..., "folders": {"<key>": n}, "total": n}`), written as today
  under the lock.
- A folder's `slurm.max_jobs` and `slurm.max_submissions_per_day` apply to
  that folder's counts.
- New global-only settings `slurm.user_max_jobs` and
  `slurm.user_max_submissions_per_day` cap the totals (the cost bound; the
  user pays per user). Unset means no user-wide cap, which is today's
  behaviour with per-folder counts.
- Jobs submitted by an older walls (comment without a folder key) count
  toward the user totals only.

## 3. What does not change

- Limits are set only on the host, read once at box start, and never
  visible or writable as configuration from a box.
- Refusals still happen before anything is created, and refused
  submissions are not counted.
- The broker's option table, rate limit (one request a second, bursts of
  10) and connection cap (`MAX_CONNECTIONS = 8`, `broker.py:65`) stay.

## 4. Tests (for walls' own suite)

1. `walls-limits` prints every key with the values from the folder's
   effective configuration, and live/submission counts that change after
   a submission and after a job ends.
2. With two folders A and B: B's submissions do not reduce A's
   `submissions_left`; both reduce `user_submissions_left`; A is refused
   with "later"/"tomorrow" at its own limit while B still submits.
3. Each refusal kind returns its exit code and message prefix; a
   per-job-limit refusal is "never" even when counts are also exhausted.
4. `--test-only` returns the same code a real submission would, submits
   nothing and does not change the count.
5. A group whose second line Slurm rejects leaves no job behind (the first
   is cancelled) and changes no count; a group over the job limit is
   refused before anything is submitted.
6. A simulated `sbatch` timeout after Slurm accepted the job returns the
   job id; a timeout before acceptance returns a clean failure; neither
   leaves a duplicate.
7. A refused submission still creates no ledger folder and no count
   (regression test for today's behaviour).
8. Old-format comments (`walls:<number>`) count toward user totals only.

## 5. Effect on the phasic cluster plan

With parts 1-2, the session checks `walls-limits` before sizing a gate and
reacts to refusals by exit code; with part 4 a gate's two arrays go in as
one group; with part 5 no timeout rule is needed. The plan's §4.4 and §7
would then point to walls instead of stating rules for the session.
