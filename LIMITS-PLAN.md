# Plan: Slurm limits that explain themselves to a box (v2)

Status (2026-12-10): built, phases 0 to 5, one commit each; section 9 says
where the result differs from the text and what was run on the cluster.
v1 was based on
`walls-limits-proposal.md` (written in a box against the installed 0.3.3)
and checked against the source of 0.3.4 in this repository. v2 takes in
three adversarial reviews of v1 against the code (security, concurrency and
correctness, interface and compatibility); section 8 lists what each
changed. File:line references are to the current tree.

The environment-variable idea (`WALLS_SLURM_*`) was built and then removed
in favour of this plan; what is kept from it is the check that partition
names are plain names (`config.py`, `_check_format`), uncommitted.

## 1. Goal

A program in a box (Claude Code, gwf, a shell plugin) can find out, before
submitting, what it may submit and how much is left, and can tell from a
refusal whether to wait, wait until tomorrow, or give up. No user has to
write rules about limits into the program's instructions.

Non-goals: changing which Slurm options are allowed or how per-job limits
are checked. Slurm's own refusals (QOS, association limits) are passed
through as today.

## 2. Invariants that must hold after every phase

- **I1. Nothing from the box decides policy.** Limits are set only on the
  host, read once when a box starts (`Broker.limits`, assigned at
  `broker.py:422`), and never readable or writable as configuration from a
  box. Nothing a box sends (cwd, `--chdir`, environment, comment, script)
  decides a limit, a count, or which folder a job is counted under.
- **I2. A refusal before Slurm is called leaves nothing behind.** Once
  `_new_job_dir` has made a folder, every outcome other than "Slurm returned
  a job id" or "settled by the claim protocol (3.4)" removes it, enforced
  structurally (one `try/finally` around everything from `_new_job_dir` to
  the reply), not per branch. Stated exceptions: a folder whose submission
  was settled as abandoned (3.4) is kept until pruned, so that a late job
  finds its files; a job cancelled by the read-back check (3.2) was really
  submitted and stays counted and recorded.
- **I3. Counting, submitting and recording are one step under the per-user
  lock** (`_locked`, `broker.py:566-567`), including timeout settling.
- **I4. Permanent refusals come first.** Per-job checks (`plan_sbatch`), the
  dependency check and the "can never fit by count" checks run before the
  "not now" count checks, so a request that can never be accepted is never
  reported as `later` or `tomorrow`.
- **I5. Upgrading never raises or lowers what a user could run.** With any
  existing configuration, the user-wide bound after the upgrade equals the
  largest bound any box could reach before it.
- **I6. Bounded work under the lock.** No request can make a broker hold the
  lock for longer than a fixed number of Slurm calls (each bounded by
  `COMMAND_TIMEOUT`) plus work linear in the number of ledger folders.
- **I7. A job runs its script only if its claim says `started`** (3.4), and
  fails closed on anything else.

## 3. Design

### 3.0 Fixes to the current code that this work depends on

Found by the reviews; they exist in 0.3.4 today.

- **Unbounded option values.** `--array` and `--dependency` have no length
  cap (`slurm.py:182-183`, `:208-215`); `0,0,0,...` collapses to one task
  (`parse_array` uses a set, `slurm.py:112-126`). A value over 128 KiB makes
  the real `sbatch` fail at exec with `E2BIG`, an `OSError` that
  `_run_command` does not catch (`broker.py:541-545`); the job folder, with
  up to 4 MiB of script and 1 MiB of environment, is left behind (the
  `rmtree` at `broker.py:709-711` covers only the writes), and pruning
  happens only at a box start. At one request a second that fills the home
  folder. Fix: a 4 KiB cap on every option value in `take`
  (`slurm.py:430`); `--dependency` ids deduplicated and at most 100;
  `_run_command` catches `OSError` and returns exit 1 with the reason; I2
  made structural (above).
- **Dependency check is quadratic and under the lock.** Each id not among
  the live jobs calls `_job_dir`, which sorts and reads every ledger folder
  (`broker.py:640-648`, `:685-689`). Fix: build the id-to-folder index once
  per request; with the cap above this bounds the work (I6).
- **A job accepted by Slurm can be lost.** `_count_submission` runs before
  `jobid` is written (`broker.py:727-728`); if writing fails (home quota),
  the reply is "internal error", exit 1, and the job, live and without
  `jobid`, is pruned after a day while the caller may resubmit. Fix: write
  `jobid` first; any exception after Slurm returned a job id replies
  `unknown` (74) with the job id.
- **Refusal messages point to the wrong scope.** They say
  `walls config set slurm.max_jobs VALUE` (`broker.py:677`, `:682`), which
  writes to the box's *current* folder (`cli.py:29-38`). New text names the
  scope explicitly (`--folder <walled folder>` or `--global`) and says that
  a new value takes effect in boxes started after the change.

### 3.1 `walls-limits`: a read-only report in the box

A new client name `walls-limits` in `shim.COMMANDS` (`shim.py:21`), served by
`Broker.handle`. The job box gets a stub under the same name (stub loop in
`ensure_ledger`, `broker.py:223`).

- `walls-limits` with no arguments prints the report; `walls-limits --help`
  prints what each key means (exit 0); any other argument is refused as
  `never` (77).
- Output on stdout, one `key=value` per line. The first line is `format=1`.
  Later versions only append keys; none is renamed, removed or given a new
  meaning. Consumers parse by name and ignore unknown keys.
- Values contain only `[A-Za-z0-9._+,:-]` (possibly empty), so
  `while IFS='=' read -r k v` in POSIX sh reads them safely.

Keys (all counts are whole numbers; all `*_left` are at least 0):

| key | meaning |
|---|---|
| `format` | `1` |
| `max_jobs` | this folder's cap on live jobs from its boxes (tasks counted) |
| `live_jobs` | live jobs (tasks) from this folder's boxes |
| `user_max_jobs` | cap on live jobs from all the user's boxes |
| `user_live_jobs` | live jobs (tasks) from all the user's boxes |
| `jobs_left` | `min(max_jobs - live_jobs, user_max_jobs - user_live_jobs)`: what can be added now |
| `max_submissions_per_day` | this folder's daily cap (one `sbatch` call = one submission, an array counts once) |
| `submissions_today` | this folder's submissions today |
| `user_max_submissions_per_day` | daily cap over all boxes |
| `user_submissions_today` | all boxes' submissions today |
| `submissions_left` | `min` of the two remainders |
| `max_tasks_per_submission` | `min(max_array, max_jobs, user_max_jobs)`: the largest submission that can ever be accepted |
| `max_array` | tasks in one array (a count, not an index) |
| `max_time_s` | time limit of a job, seconds (a multiple of 60: Slurm counts minutes) |
| `default_time_s` | time limit given to a job that asks for none (= `max_time_s`) |
| `max_cpus` | CPUs of a job (`ntasks` × `cpus-per-task`) |
| `max_mem_mb` | memory of a job, MiB |
| `default_mem_mb_per_cpu` | memory given per CPU when none is asked for (1024, at most `max_mem_mb` in all) |
| `account` | account every job is charged to; empty when none is set |
| `partitions` | comma-separated partitions a job may name; empty when none may be named |
| `day_ends_s` | seconds until the daily counts reset |
| `day_ends` | the same moment, ISO 8601 in UTC (`2026-12-11T00:00:00+00:00`) |

- **Where the numbers come from.** Caps from the box's snapshot
  (`Broker.limits`). Live counts from one `squeue --me` (`live_jobs()`), split
  by folder as in 3.5, leaving out jobs whose claim is `abandoned` (3.4).
  Daily counts from `submissions.json`, read without the lock (it is
  replaced atomically); an `OSError` (such as `ESTALE` on NFS) is retried
  three times and never answered with advice to delete the file.
- **If `squeue` fails** the fixed keys are still printed, the count keys are
  left out, and the exit is 75 with the `later` prefix.
- Throttled like every request (`_throttle`, 1/s, burst 10); one `squeue`
  call each, the same as a box's own `squeue`.
- **What is new to the box:** the daily totals and the user-wide caps.
  `squeue --me` and `sacct` in a box already show every job of the user
  with its `walls:N` comment (`slurm.py:320`, `:535`), so live counts are not
  new.
- **Discoverability.** Every count refusal and the `--help` of `sbatch`'s
  refusal text name `walls-limits`; the overview page documents it.

### 3.2 Refusals a program can classify

**Contract.** When walls itself refuses or cannot settle a request, exactly
one line of stderr matches

    ^walls: (refused \((later|tomorrow|never)\)|unknown): 

and the exit code is 75 (`later`), 76 (`tomorrow`), 77 (`never`) or 74
(`unknown`). The exit code is a hint; **the stderr line is the contract**:
with `sbatch --wait`, walls returns the job's own exit code
(`final_exit_code`, `broker.py:772`), which can be 74-77, but a job's stderr
never reaches `sbatch`'s stderr. Exit 1 without such a line is Slurm's own
failure (its code and text, passed through) or a bug in walls.

- `later`: may succeed without any change on the host, after waiting.
- `tomorrow`: may succeed after the daily counts reset (`day_ends_s`).
- `never`: will be refused again until the request or the host
  configuration changes.
- `unknown`: walls cannot say whether a job exists; the message gives the
  job id when one is known. Look with `squeue`/`sacct` before resubmitting.

Every site, with its kind:

| site | kind |
|---|---|
| connection cap, any command (`broker.py:489-491`; the command is not yet known) | later |
| malformed or oversized request, any command (`_read_request`, `broker.py:501-503`, `:1070-1096`) | never |
| `sbatch`: working directory not absolute (`broker.py:653`) | never |
| `sbatch`: script file cannot be opened (`noscript`, `broker.py:1104-1109`); the text after the prefix is walls' own, not the client's | never |
| `sbatch`: anything `parse_sbatch`/`plan_sbatch`/`job_environment` refuses (`PolicyError`) | never |
| `sbatch`: `--dependency` not allowed (moved before the count checks) | never |
| `sbatch`: `njobs > min(max_jobs, user_max_jobs)`, or a jobs cap of 0 | never |
| `sbatch`: a daily cap of 0 | never |
| `sbatch`: folder or user live-job cap reached | later |
| `sbatch`: folder or user daily cap reached | tomorrow |
| `sbatch`: lock not obtained within `LOCK_WAIT` (3.3); the message names the holder's host and pid | later |
| `sbatch`: `squeue` failed or its output unreadable while counting (`broker.py:610-614`; unreadable output lasts as long as the job that causes it) | later |
| `sbatch`: `submissions.json` corrupt (`ValueError`/`KeyError`; an `OSError` is retried, then `later`) | never (needs the host) |
| `sbatch`: `_run_command` cannot run `sbatch` (`OSError`, 3.0) | never |
| `sbatch`: timed out and settled as abandoned (3.4) | later ("nothing ran; safe to submit again") |
| `sbatch`: outcome cannot be settled (3.4) | unknown |
| `sbatch`: exception after Slurm returned a job id (3.0) | unknown (with the job id) |
| `sbatch`: read-back over a limit, claim obtained as `abandoned`, so the script never runs (3.4) | never; the submission stays counted (I2) |
| `sbatch`: read-back over a limit, claim already `started` | unknown ("job N started before it could be stopped and was cancelled") |
| `sbatch`: the read-back's `squeue` fails three times (20 s each), claim obtained as `abandoned` | later ("could not be checked ... stopped before it ran"); the submission stays counted |
| `sbatch`: the read-back's `squeue` fails three times, claim already `started` | the usual answer, with a warning on stderr that the limits could not be checked |
| `sbatch`: the read-back's `squeue` says "Invalid job id", or lists nothing | the usual answer: the job is over |
| `sbatch` client: connection closed without an exit line after the request was sent (perl client, `shim.py`) | unknown |
| `walls-limits` with an argument other than `--help` | never |
| `walls-limits`: `squeue` failed | later (fixed keys still printed) |
| internal error before Slurm was called | exit 1, "internal error" (a bug; folder removed by I2) |
| `squeue`, `scancel`, `sacct`, `sinfo`, `scontrol`, `walls-job-log` refusals | exit 1 and today's text, unchanged |

- Implementation: `Refused(kind, text)` with `kind` in
  `later|tomorrow|never|unknown|None`; `PolicyError` maps to `never` when
  raised during `sbatch`, to `None` (exit 1) for the other commands.
  `_serve` formats the line. Tests that match on message text with
  `match=` are updated (`test_slurm.py:388`, `:409`, `:422`, `:486-488`,
  `:904`, `:913`, `:921`, `:1025`).
- When both the folder and the user cap are hit, the message names both.
- No refusal or success text contains `error:` unless Slurm's own text does
  (gwf treats `error:` on stderr as a failure, `SLURM-PLAN.md` 3.7).
- `broker.log` records the kind.

### 3.3 `--test-only` and the lock

- **`--test-only` checks counts too, without the lock.** It works on a
  snapshot (as `walls-limits` does): `plan_sbatch`, the dependency check,
  the "never fits" checks, then the count checks, then Slurm's own
  `--test-only`, all outside the lock. It creates and counts nothing and
  gives the same kinds as a real submission. The real submission checks
  again under the lock.
- **The lock gets a timeout.** `LOCK_WAIT`, a module attribute (tests set it
  small), is 3 × `COMMAND_TIMEOUT` + 60 s = 420 s: longer than the longest
  legitimate hold (`squeue`, `sbatch`, settling's `squeue`), so a slow
  controller never turns a waiting submission into a refusal, while a
  stopped or hung holder no longer blocks every box forever. Taken by
  polling `flock(LOCK_NB)`; waiting order is not promised. The holder
  writes its host and pid to `lock.holder` (inside the ledger) so the
  refusal can name it. The prune at box start (`broker.py:449-458`, once per
  box) uses the same timeout and is simply skipped if it times out (the
  next box start prunes). `walls slurm prune` on the host (`cli.py:251-261`)
  uses the same timeout and reports the holder.
- Work done under the lock is bounded (I6): one `squeue`, one `sbatch`, and
  on a timeout one more `squeue`; `scancel` calls are made after the lock is
  released.

### 3.4 Settling a timed-out submission: the claim file

Today an `sbatch` that does not answer within `COMMAND_TIMEOUT` keeps the
job folder and says "not known whether the job was submitted"
(`broker.py:719-723`). A caller cannot know, and may run a job twice.

A **claim** in each job folder decides, once and atomically, whether the job
may run its script.

- **Creating a claim** (both sides): write the text to a temporary file in
  the job folder, `fsync`, then `os.link(tmp, "claim")`. `link` is atomic,
  fails if `claim` exists, and makes the file appear with its content, so
  there is no empty-claim window. On NFS, an `EEXIST` caused by a lost reply
  is detected by `st_nlink == 2` on the temporary file (the link was made).
  The temporary file is removed afterwards.
- **Texts:** `started <job id>` (written by `job_run`; the id is
  `SLURM_ARRAY_JOB_ID` for an array task, else `SLURM_JOB_ID`) and
  `abandoned` (written by the broker).
- **`job_run`** (on the compute node, outside any box) first validates that
  its argument is a ledger job folder (as `job_argv` does today,
  `broker.py:1182-1184`), never creates the folder, then tries to create the
  claim `started <id>`. If the claim exists it reads it: exactly
  `started <id>` (another task of the same array) means go on; anything
  else (`abandoned`, unreadable, malformed, any `OSError`, the folder gone)
  means print `walls: this job was given up by the broker; nothing was run`
  and **exit 1** (not 0: a job that did nothing must not satisfy an
  `afterok` dependency).
- **The broker on a timeout**, still under the lock, tries to create
  `abandoned`.
  - Created: no task of this job will ever run its script. The submission
    is not counted. The broker releases the lock, then looks for the job by
    its comment and cancels it if found (best effort; if `squeue` fails or
    does not list it yet, it is cancelled later, see "ghosts"). Reply
    `later`: "the submission timed out and was given up; nothing ran; it is
    safe to submit again".
  - Exists as `started <id>`: Slurm did take the job and a task has started.
    The broker takes the id from the claim (no `squeue` needed), writes
    `jobid`, counts the submission, runs the read-back check, and answers as
    for a normal submission, without the "did not answer in time" line.
  - Anything else (`OSError`, unreadable claim): `unknown`, as today.
- **Ghosts.** An abandoned job may reach Slurm after the broker looked. It
  stays pending with its `walls:N` comment until it starts and exits 1.
  Live-job counts (3.5, 3.1) leave out jobs whose folder has an `abandoned`
  claim, and every broker that sees such a job while counting cancels it
  after releasing the lock.
- **The read-back check** (`broker.py:729-733`) uses the same claim: before
  cancelling an over-limit job the broker creates `abandoned`. If that
  succeeds the job's script never runs, whether or not `scancel` works
  (`never`). If the claim is already `started`, the job is cancelled and the
  reply is `unknown` with the id.
- **Pruning** (`broker.py:930-945`): a folder whose claim is `started <id>`
  counts as submitted with that id (kept `keep_days`, never removed while
  live); a folder whose claim is `abandoned` is removed once no live job
  carries its number; a folder with neither is treated as today.
- **Duplicate guard.** gwf 1.7.2 retries `sbatch` on any failure, three
  attempts 0, 1 and 2 s apart (`gwf/utils.py:216-251` on
  `call_submit_command`, `gwf/backends/slurm.py:111-116`), so every
  remaining `unknown`, and every reply that never reached the client, is
  followed within seconds by the same request. When the broker answers
  `unknown`, or cannot deliver the reply to an accepted submission
  (`_reply` raises `OSError`), it records a digest of the request (box
  folder, cwd, arguments, script, environment) with the job id or folder
  number in `recent-unsettled.json` in the ledger, under the lock. An
  identical request from the same folder within 10 minutes is not
  submitted: it gets `unknown` again, naming the earlier job id or number
  ("an identical submission 40 s ago may have been accepted as job N; look
  with squeue"). Entries older than 10 minutes are dropped. This turns a
  likely duplicate into a failure the user sees.
- **Mixed versions.** A job submitted by a new broker but started by an
  *older* installed walls (an in-place downgrade) ignores the claim. Jobs
  submitted by an older broker get a claim from the new `job_run`, which is
  harmless. Requeued or restarted tasks find `started` and run again, as
  today.

### 3.5 Counting per folder, under a user-wide cap

- **Which folder a job belongs to.** `spec.json` gets a new field
  `"box_folder"`: `config.folder_key` (`config.py:124-126`) of the walled
  folder the box was built for (`launch.cwd`), passed to `Broker` by
  `open_session`. It is never taken from the request. The existing
  `LedgerJob.folder` (`broker.py:901-902`), which is `submit_dir`, the cwd
  the box sent, is renamed `submit_dir`, and `walls slurm jobs` labels it
  "submitted from" (`cli.py:285`).
- **Mapping live jobs.** A live job counts as a box job only if its comment
  matches `fullmatch(r"walls:(\d{1,18})")`; its folder is read from
  `jobs/<n>/spec.json`, and when `jobs/<n>/jobid` exists it must equal the
  job id `squeue` gave. Any mismatch, a missing or unreadable `spec.json`, or
  a job from an older walls (no `box_folder`) counts toward the user total
  only. Comment text is never used as a path.
- **Daily counts.** `submissions.json` becomes
  `{"date": D, "count": n, "total": n, "folders": {"<folder>": n}}`. `count`
  equals `total` and is kept so that brokers of older walls (already running
  boxes, other installations sharing the ledger) still read the file. The
  new reader prefers `total` and falls back to `count`. An older broker that
  writes the file drops `folders`, which resets folder counts for the rest
  of the day; the user count is unaffected.
- **The day is the UTC day** (was the broker's local date,
  `broker.py:810`, `:813`), so brokers with different `TZ` (front end versus
  `srun`) agree, and `day_ends` matches the box's own clock. The stored date
  is never moved backwards. Reads go through a `_today()` function (tests
  patch it).
- **Caps.**
  - A folder's effective `slurm.max_jobs` and `slurm.max_submissions_per_day`
    (`config.effective(raw, folder)`) cap that folder's counts.
  - New global-only settings `slurm.user_max_jobs` and
    `slurm.user_max_submissions_per_day` (added to `GLOBAL_ONLY_KEYS`,
    `config.py:87`) cap the totals. Their default, `auto`, is computed when
    a box starts: the largest value of the corresponding folder setting in
    the global table, the defaults, and every folder table of the
    configuration. That is the largest user-wide bound any box could reach
    before the upgrade, so nothing is raised or lowered (I5) and no
    configuration needs changing. A number sets the cap explicitly.
  - `open_session` computes the user caps from `config.effective(raw)` and
    the raw folder tables, and passes them in `Limits`.
  - `walls config show` and `walls doctor` print the user caps and, for
    `auto`, which table they come from.
  - Each box keeps the caps it read at its start: boxes started at
    different times may enforce different user caps, and boxes from before
    the upgrade keep counting user-wide. Documented.
- **Checks, in order** (I4), in `_sbatch` and `--test-only`:
  `njobs > min(folder cap, user cap)` or a cap of 0 → `never`;
  folder live + njobs > folder cap or user live + njobs > user cap → `later`;
  folder day ≥ folder cap or user day ≥ user cap → `tomorrow`.
- **Folder caps are cooperative, not a security boundary.** All boxes of a
  user share one box home, so a hostile box can plant code that runs in
  another folder's box (`SLURM-PLAN.md` 1) and get jobs counted there. The
  user caps are what bound a hostile box. Folder tables match the exact
  path only (`config.py:369`): a box in `A/sub` is its own folder, with the
  global caps. Both are documented. Restricting `scancel` to jobs from the
  same folder becomes possible with `box_folder` recorded; it is left as an
  open item, not part of this plan.

### 3.6 All-or-nothing groups: not built

Two related submissions can be made all-or-nothing as **one array** (the
task id chooses baseline or candidate; `SLURM_ARRAY_TASK_ID` reaches the
job's box, `broker.py:81-85`). Limits of this pattern, to be documented with
it: all tasks get the same time, memory and CPUs; the array must fit
`max_tasks_per_submission` and `jobs_left`; gwf cannot use it (one target per
job). If real need remains, the safe design is broker-side: submit every job
held, release all once all were accepted, cancel all otherwise, so that a
cancelled job never ran (`--hold` stays out of the box's option table).

## 4. Phases

One release, because `walls-limits` must not change the meaning of a key
after it first appears. Order of work:

0. **Fixes of 3.0**, with their own tests, first: value caps, dependency
   dedup and index, `OSError` in `_run_command`, structural I2, `jobid`
   before the count, refusal texts with explicit scope.
1. **Refusal kinds (3.2)** and the lock timeout (3.3).
2. **Claim protocol (3.4)** in `job_run`, the timeout path, the read-back
   path, pruning, and the duplicate guard.
3. **Per-folder counting and user caps (3.5):** `box_folder`, the new
   `submissions.json` with the old reader's view kept, the UTC day, the two
   new settings, `config show` and `doctor`.
4. **`walls-limits` (3.1)** and **`--test-only` with counts (3.3).**
5. **Docs:** overview page (the report and its keys, the refusal contract and
   the `--wait` caveat, per-folder semantics, the one-array pattern),
   `_README.md` (the sentence "limits per user, not per folder" changes),
   `docs/pages/cli.qmd` regenerated, `CHANGELOG.md`, `OPEN-ITEMS.md` (the
   lock-timeout item closed; what is unit-tested only; `scancel` per folder
   as a new open point), and a pointer from `SLURM-PLAN.md` 3.5.

## 5. Tests (unit, with the existing stand-in runner for Slurm)

Phase 0
1. An `--array` or `--dependency` value over 4 KiB is refused; duplicate
   dependency ids are collapsed; more than 100 are refused.
2. `sbatch` failing to start (`OSError` from the runner) replies exit 1 and
   leaves no job folder; the same for any exception between `_new_job_dir`
   and Slurm's answer (I2).
3. Writing `jobid` fails after Slurm accepted: reply `unknown` with the id;
   the job is not lost to `walls-job-log`.

Kinds and lock
4. Every row of the table in 3.2 gives its code and exactly one matching
   stderr line; Slurm's own `sbatch` failure keeps its code and has no such
   line.
5. A per-job refusal, a bad dependency, and `njobs` over a cap are `never`
   even when counts are also exhausted; caps of 0 are `never`.
6. Lock held by another process longer than `LOCK_WAIT` (set small): `later`
   naming the holder, nothing created; held shorter: the submission waits
   and succeeds (the existing `test_submissions_wait_for_the_ledger_lock`,
   `test_slurm.py:1050-1063`, still passes).

Claim
7. (a) timeout, job never reached Slurm: claim `abandoned`, `later`, no
   count, folder kept; (b) timeout, job pending: `abandoned`, job cancelled
   after the lock is released, a later `job_run` exits 1 without starting a
   box; (c) timeout, claim already `started <id>`: id from the claim,
   counted, read-back run, no "did not answer" line; (d) two `job_run`
   processes for tasks of one array (separate processes): both run;
   (e) claim cannot be created: `unknown`; (f) `job_run` with an unreadable
   or malformed claim, or a missing folder: exits 1 without running.
8. Read-back over a limit: claim obtained → `never`, counted, script never
   runs even if `scancel` fails; claim already `started` → `unknown` with id.
9. Ghosts: a live job whose folder has an `abandoned` claim is not counted
   and is cancelled after the lock is released.
10. Pruning with `started` and `abandoned` claims.
10b. Duplicate guard: after an `unknown`, and after a reply that could not
    be delivered, an identical request from the same folder within 10
    minutes is not submitted; a different one, or one from another folder,
    is; entries expire.

Counting
11. Two folders A and B, A's cap below the user cap: B's jobs and
    submissions do not reduce A's remainders except through the user cap; A
    is refused at its own cap while B still submits; both at the user cap;
    the refusal names the cap(s) and `walls-limits`.
12. `auto` user caps: with the default configuration, with a raised global
    value, and with a folder value above the global one, the user cap equals
    the largest; behaviour equals 0.3.4 in each case (I5).
13. `submissions.json`: the 0.3.4 reader (`int(data["count"])`) reads a file
    written by the new code; the new reader reads a 0.3.4 file; a write in
    0.3.4's format drops `folders` but keeps the user count.
14. UTC day rollover through a patched `_today()`; the stored date never
    goes back.
15. Old live jobs (no `box_folder`) and jobs with a mismatched `jobid` count
    toward the user total only; a comment `walls:12abc` is not a box job.
16. A box cannot choose its folder: `cwd`, `--chdir` and the environment do
    not change `box_folder`.

Report and test-only
17. `walls-limits`: `format=1` first, every key, values in the stated
    character set, counts changing after a submission and after a job ends;
    `--help`; another argument → 77; `squeue` failure → fixed keys only and
    75; the job box stub exists.
18. `--test-only` gives the code a real submission would, creates no
    folder, counts nothing, and does not take the lock.

## 6. To verify on the cluster after building

- `link()`-based claim creation on the file system that holds `~/.walls`,
  from a compute node and the front end at once, and an array of 16 tasks
  starting together.
- `sbatch` timeouts cannot be produced on demand; covered by the stand-in
  only.
- The UTC day and `day_ends_s` in a box across midnight.
- gwf 3.0.0 with the new exit codes and texts, and whether gwf 3.0 still
  retries `sbatch` on failure as gwf 1.7.2 does (1.7.2 was read: it fails
  on a non-zero code or `error:` on stderr, `gwf/backends/utils.py:33`, and
  retries `sbatch` three times; 3.0 was not available to read).

## 7. Decisions taken

- Environment variables dropped for one command that reports limits and
  usage (author, 2026-12-10).
- The exit code is a hint; the stderr line is the contract (`--wait`).
- User-wide caps are new global-only settings defaulting to `auto` (the
  largest existing bound), not the reuse of the folder settings that v1
  proposed (review, interface H1: `walls config set` writes to the folder by
  default, so most raised limits are folder values and v1 would have cut
  them back to 4 jobs and 20 a day).
- The daily count follows the UTC day.
- Groups are not built; one array is the documented pattern.

## 8. Review of v1 (three adversarial reviews, 2026-12-10)

Each finding was checked against the code before being taken in.

Security
- Unbounded `--array`/`--dependency` values leave job folders behind at one
  request a second (exists in 0.3.4) → 3.0, I2 structural, test 1-2.
- Lock held for hours by a dependency list → 3.0 (dedup, cap, index), I6,
  `--test-only` without the lock.
- Claim written in two steps; `job_run` failing open → `link()` creation,
  fail closed (I7).
- New `submissions.json` stops older brokers → `count` kept.
- `LedgerJob.folder` is box-controlled; comment parsing unpinned →
  `box_folder`, strict comment match, `jobid` cross-check.
- Folder caps are not a boundary → stated in 3.5 and in the docs.
- Abandoned job exiting 0 satisfies `afterok` → exit 1.
- `walls slurm prune` lock without timeout → same timeout.

Concurrency and correctness
- Old-format reader, empty claim, finding the started job's id through
  `squeue` (gone for short jobs) → `count` kept, `link()`, id in the claim.
- "Never fits by count" classified `later` (arrays above the jobs cap, caps
  of 0) → `never`, `max_tasks_per_submission`.
- `LOCK_WAIT` 30 s shorter than a normal hold → 420 s, holder named.
- I2 and I4 contradicted by read-back, timeouts and the dependency check →
  invariants restated, dependency check moved, read-back through the claim.
- Exception after acceptance loses the job → `jobid` first, `unknown`.
- Uncovered refusal sites → full table in 3.2.
- Lockless `submissions.json` read on NFS → retry, no deletion advice.
- Brokers with different `TZ` → UTC day.
- Prune runs once per box start, not in rounds → wording fixed.

Interface and compatibility
- The tightening of v1's 3.5-D hits the documented way of raising limits →
  `user_*` settings with `auto`.
- Unknown outcome when the client loses the connection → client exits 74.
- Addendum: gwf 1.7.2 retries `sbatch` on any failure (read in its source),
  so every `unknown` invites a duplicate → duplicate guard in 3.4.
- No discovery of `walls-limits`; refusals hide that limits are a snapshot →
  refusal texts and `--help`.
- Output contract: `format=1`, append-only keys, character set,
  `day_ends_s`, units spelled out, defaults reported,
  `max_tasks_per_submission`.
- `walls-limits` failing with no output when `squeue` fails → fixed keys and
  75.
- One prefix rule, exactly one line.
- One-array pattern's limits documented.

## 9. As built (2026-12-10)

Where the code differs from the text above:

- **3.0, value cap.** The 4 KiB cap holds for every option value except
  `--wrap` and `--export`, which keep their 64 KiB (author, 2026-12-10):
  they become the script and the environment file and never reach Slurm's
  command line.
- **3.5, `auto`.** "The global table, the defaults" is read as one value:
  the global setting, or the built-in default where nothing is set
  globally. Taking the default as well as a lower global value would have
  raised the user's bound (I5).
- **3.4, pruning.** A folder with an `abandoned` claim *and* a job id (a
  job stopped by the read-back check) is kept like any recorded job
  (`keep_days`, and while live); only given-up folders without a job id go
  as soon as no live job carries their number.
- **3.3/3.4.** The `squeue` that looks for a given-up job runs after the
  lock is released (3.4), not under it (3.3 counted it into `LOCK_WAIT`).
- **3.1.** `walls-limits` leaves given-up jobs out of its counts but does
  not cancel them; only a submission does.
- **3.2.** Only the first line of a refusal can match the pattern: a later
  line that would (text that came from the box) is indented by a space.
- **Client.** The perl client ignores SIGPIPE, so that it reads the answer
  of a broker that refused the connection at its cap without reading the
  request.

Section 6, run on the cluster (Slurm 25.11.6, home on NFS 4.2): see
`OPEN-ITEMS.md`. In short: the claim made with `link()` held in 1500
three-way races between the front end and two compute nodes and for a
16-task array; `sbatch` timeouts *can* be produced, with a stand-in `sbatch`
in `slurm.bin_dir` that submits for real and answers late, and all three
outcomes were seen; gwf 3.0.0 does not retry `sbatch`, gwf 1.7.2 does (three
attempts). Not run: a box across midnight UTC, and walls 0.3.4 and this
version on one ledger at the same time.
