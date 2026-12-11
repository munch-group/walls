# Plan for the open items

Status (2026-12-11): C1 to C6 are built; the decisions of D are taken (table in D); E, A, B and C7 to C23 are not started. Version 8, after seven review
rounds; the seventh found no major issue (see "Review history" at the end). It covers every entry of
`OPEN-ITEMS.md` as it is in the working tree, including the holes the
reviews found that were in no list (C1 to C7, C9, C11; listed in
`OPEN-ITEMS.md` since).

Groups: safety rules for real runs (S), decisions (D), tidy the list (E),
fix now (A), run for real (B), build (C).

Rules for the work: one commit per step on `main`, never push. After each
step the entry is removed from `OPEN-ITEMS.md`, or cut down to what is still
open. `LIMITS-PLAN.md` section 7 stays closed. A C step that changes what
happens at a launch or in the broker adds a `test/cluster` script that shows
it for real; the commit names it. "One commit per step" means one commit
per part for the large steps: C1 (record and seeding; the `walls config`
command; `extra_args`), C2 (one start helper that already takes the
environment of C4, used by `supervise`; then `run_in_box`; the probes and
`images.run`; the broker's order), C3 (one per rule), C4 (the environment
builder and lookup; the call sites; `job_run`), C6, C11, C17. `TESTED.md`
is created with the first C step. A1 and A3 are done before C1, so that
every commit has a working `pixi run test` and a hang names its test.

Order: the questions of D are asked first. C1 to C6 are escapes, confirmed
in the code or by running, and are built first, before A and B. Then E, A,
B, and the rest of C in its order.

**"A place a box can write"** means the same in every step below: the
folders walls has ever walled and the read-write mounts it has ever given
(the record of C1), the box home, and the scratch folders. Not only those
of the launch at hand: all boxes share one box home, so the agent of one
folder runs code in the boxes of the others. A path "is in such a place"
when the path as given, any path met while following its links one at a
time, or its real path is in one. (Looking only at the two ends misses a
link of your own outside every such place that leads into a walled folder,
where a box then turns the next part into a link.)

## S. Safety rules for every real run

A real box with Slurm access is running on the real ledger (`~/.walls`, job
12439592), and this session runs inside your tmux server.

- **S1. Own everything.** A fresh `WALLS_HOME` per run series with its own
  `paths.images`; `APPTAINER_CACHEDIR` outside the home; `walls image pull`
  never with `--force`, and with `--name` except in the one test of the
  plain pull, which runs in a `WALLS_HOME` that has no image yet.
- **S2. Ledger numbers.** Before the first submission, write a base of its
  own to each test ledger's `slurm/last-job-number` (900000, 910000, ...).
  Until C9 a broker takes a live job with the comment `walls:N` for its own
  when its folder `jobs/N` has an `abandoned` claim, and cancels it.
- **S3. Code under test.** The harness runs walls from the worktree's own
  `src` at the commit under test (a pending job starts whatever code is at
  the path it was submitted with), given as an absolute path and with
  `python -P`, so that the walled folder is not on Python's module path
  (C5 refuses that). The harness and its scripts are in a second worktree,
  so that checking out `v0.3.4` in the first (B1) does not remove them.
- **S4. No name-based killing, nothing of yours configured.** Clean up by
  recorded process number, job id and path; never `pkill`, `killall` or
  `scancel -u`. `tmux` only as `env -u TMUX tmux -L walls-test`, `screen`
  with a private `SCREENDIR`. `walls push` tests run under a throwaway
  `HOME` and `XDG_CONFIG_HOME` (walls drops `GIT_CONFIG_GLOBAL` for its own
  git, so that variable protects only the harness's git). Every test that
  changes `HOME` starts with a guard that checks `HOME`, `WALLS_HOME` and
  `XDG_*`.
- **S5. Acceptance check of every script:** by `sacct`, no job of yours that
  the test ledger does not know ended CANCELLED in the run's time window.
  Checks of the user totals subtract the jobs of your real box.
- **S6. At most 4 live test jobs** with a `walls:` comment at any time, held
  ones included: they count against the job allowance of your real box
  (16), which runs the installed walls. A run that needs more waits for a
  time you name (D13).
- **S7. Nothing outside the test setup is probed without your word.** B6
  (your own listeners) and B7 (the site's proxy) only list and connect
  without sending anything, and only after D13.
- **S8. Scripts live in the repository** (`test/cluster/`), with the command
  and result written to `TESTED.md`.

## D. Decisions (yours)

**Decided on 2026-12-11** (the text of each question is kept below):

| | Decision |
|---|---|
| D1 | Settled by C2 (built). |
| D2 | (b): retry a failing `squeue`, then stop the job through its claim. |
| D3 | Refuse Slurm access in a box that shares the host's processes, unless a setting allows it. This replaces the warning built with C2. B3 still runs, to document. |
| D4 | Build C14. Jobs without a recorded folder are allowed until `slurm.keep_days` has passed once. `squeue` and `sacct` hide the submit line and working folder of jobs from other folders. |
| D5 | Names only. |
| D6 | (a) build `apptainer.network = none`; (b) decide after B7; (c) write the relay's plan, with review. |
| D7 | Proxy variables go to boxes and job boxes, except a value that holds `user:password@`, which is left out with a line saying so. |
| D8 | Build `TZ`. Limits, stated in the documentation with the README's "yet" removed: relayed `srun`, GPUs, `scontrol` beyond `show job`, a read-only push clone in the box, a warning for git run on the host. |
| D9 | Pin a release for the `ubuntu` image. |
| D10 | Decide after B3. |
| D11 | Refuse to start without a setting. |
| D12 | A parent of a `PATH` `bin` folder is mounted only for folders named in a setting (default `~/.pixi`). Not the recommendation; it changes what C3 built, as step C23. |
| D13 | B6 and B7 may list and connect, both. Up to 8 live test jobs at any time (S6 says 4; 8 holds for the runs that need more). Author: Kasper Munch, with email. Version 0.4.0. Still yours: an interactive Claude session in a box, Claude Code through a relay, a real ssh session dropping, `walls push` to GitHub, the conda channel, the release itself. |

Each has a recommendation; the step named waits for the answer.

- **D1. The terminal (C2).** Until the box has a terminal of its own: warn
  at every launch on a host where a program can type into the terminal, or
  refuse to start there without a setting? Recommended: warn (built as the
  first part of C2), and build C2 at once.
- **D2. Read-back that cannot read the job (C10).** (a) leave and document;
  (b) retry on a failing `squeue`, then stop the job through its claim;
  (c) submit held, read back, release: fails closed, one more controller
  call per job. On this cluster the check has little to catch (the broker
  sets time, tasks, CPUs and memory itself; no submit filter). Recommended:
  (b).
- **D3. Slurm access in a box that shares the host's processes**
  (`--no-private-pid`, the front end). Such a box can signal the broker's
  children, read the command lines of your host processes, and shares the
  host's IPC. (Any box, private process namespace or not, can also write
  the control files of your own cgroup under `/sys`, so it can stop or
  freeze your other processes there, not run code; B3 checks it, and an
  empty folder over `/sys/fs/cgroup` is the fix to try.) Allow; warn at each start; or refuse without a setting?
  Recommended: warn now (a line at such a start, built with C2), decide
  after B3.
- **D4. `scancel`, `scontrol show job`, `walls-job-log` limited to the box's
  own folder (C14).** Build? Jobs with no recorded folder (older walls):
  allow or refuse? And should `squeue` and `sacct` hide the
  submit line and working folder of your other jobs, as `scontrol` does?
  Recommended: build; allow those until `slurm.keep_days` has passed once;
  hide.
- **D5. The environment of a finished job (C15).** Keep only the names of
  its variables, or leave and document? `script` and `rcfile` stay either
  way. Recommended: names only.
- **D6. Network.** (a) A setting `apptainer.network = none`: build now?
  (b) Job boxes without network by default? (c) The relay (C22): write its
  plan? Then: default on or opt-in; the configured proxy only, or an
  allow-list of hosts; hosts without a proxy; `ssh` and git over ssh stop
  working in a box. Recommended: (a) yes, (b) after B7, (c) yes.
- **D7. Proxy variables (C4 for boxes, C18 for job boxes).** Today they reach every box whatever is
  configured (Apptainer passes them), a `user:password@` in them included,
  and no job's box. Into boxes and job boxes by default, only when the
  value holds no `user:password@`, or only through `shell.env_pass`?
  Recommended: the second. Until you answer, C4 keeps passing them as
  today: your real box on a compute node may reach the network only through
  them.
- **D8. Not built on purpose?** Relayed `srun`, GPUs, `scontrol` beyond
  `show job` (the README says "yet"); the time zone (`TZ` into boxes, and
  into the job's spec, or jobs stay on UTC); a read-only push clone in the
  box; a warning for git run on the host in a walled repository. For each:
  build, or state as a limit. Recommended: `TZ` build (C21), the rest
  limits.
- **D9. The `ubuntu` image tag** follows the newest LTS. Pin a release
  (C21)? Recommended: yes.
- **D10. A box left behind when walls is killed with KILL.** A parent-death
  signal reaches only Apptainer's first process, so the fix is that plus a
  process group or cgroup for the box. Build, or accept? Recommended:
  decide after B3.
- **D11. A host that refuses the keyring call.** The box then shares your
  session keyring (a box of 0.3.1, without the call, read a host key).
  Warn, as today, or refuse to start without a setting? Recommended:
  refuse.
- **D12. The parent of a `PATH` folder.** A `PATH` entry `.../bin` mounts
  its parent read-only, because the programs need it (`~/.pixi/bin` needs
  `~/.pixi`; an environment's `bin` needs its `lib`). That also shows what
  else the parent holds: `~/.cargo/credentials.toml` behind `~/.cargo/bin`.
  Keep the parent and let `walls doctor` list every `PATH` mount under the
  home, so that you exclude what you do not want; or mount parents only for
  folders named in a setting (default `~/.pixi`), which breaks other tools
  until they are named? Recommended: the first.
- **D13. Things only you can do or allow.** The time for runs that need
  more than 4 live jobs (S6); leave to list and connect to your own
  listeners and the proxy (S7). An interactive Claude session in a box, on
  the front end and a compute node, on both images; Claude Code through a
  relay (B7; it needs a logged-in box home); a real ssh session dropping.
  `walls push` to GitHub over ssh and https. The author for
  `pyproject.toml`. Whether the munch-group conda channel has walls (the
  README says "once released"; PyPI has 0.3.4). Releasing: the limits work
  needs a version number, and C1 to C6 deserve a release of their own.

## C, first part: the escapes (before A and B)

- **C1. The record of what boxes can write.** *Built 2026-12-10
  (`walls/walled.py`, `walls config walled`, the allow-list for
  `extra_args`); used by the lookup of `apptainer`, the other uses come
  with C3 to C6; its cross-folder check on the cluster comes with C3.*
  walls keeps no list of the
  folders it has walled; every existing check knows only the launch at
  hand. So a box of folder B can prepare a link or a planted program in B,
  and a later launch in folder A that mounts something of B, or has B's
  environment on its `PATH`, sees nothing wrong (reproduced by the reviewer
  with `--dry-run`: `--rw <B>/data` where `data` is a link binds the link's
  target read-write). Fix: at each launch walls adds the walled folder and
  every read-write mount, by real path, to a folder in `WALLS_HOME`: one
  file per entry, named by a hash of the path and made exclusively, so
  that launches at the same time and on different hosts lose nothing. C3 to
  C6 and C16 use it. Seeded from the folders named in the configuration,
  from `box_folder` in the Slurm ledger, and by testing a candidate path
  and the folders above it against the names of the existing scratch
  folders (each is the hash of a walled path), from the source folder each
  push clone names, from the folders in `submissions.json`, and from the
  read-write mounts in the stored commands of ledger jobs; what seeding
  finds is written to the record once. `walls config` gets a command to list the
  record and to drop an entry; a dropped entry leaves a marker, so that
  seeding does not bring it back. `apptainer.extra_args` is refused when it
  carries a flag that adds or changes mounts (`--bind`, `-B`, `--mount`,
  `--overlay`, `--home`, `--fusemount`, `--workdir`, `--scratch`, also in
  their joined forms): such mounts would pass every check. Stays open:
  folders walled under another `WALLS_HOME`; a walled folder that was later
  moved, renamed or copied; read-write mounts given before the record
  existed; a folder that the cluster shows under two real paths (`/project`
  and `/faststorage/nfs-projects` are two mounts of one tree here).
  The box home and the scratch root are recorded too, so that earlier
  values of `paths.home` and `paths.work` and the folders of walls before
  `~/.walls` (seeded) stay known. `apptainer.extra_args` is checked against
  a list of flags that are allowed, not of those refused: the flags that
  add or change mounts are too many to name. A launch fails when the record cannot be written.
  Known cost, to be said in the documentation: your scratch folders show
  that a whole project tree under `/faststorage` was once walled, so
  everything in it counts as written by a box from then on.
  Check: a box of B prepares; a launch in A with `--rw <B>/data` (a link),
  with B's environment on `PATH`, and with `TMPDIR` in B is refused or
  skips the entry; the same with B known only through a scratch folder
  made by walls 0.3.4, only through the ledger, and only through the
  configuration; a dropped entry does not come back; two launches at once
  lose no entry; a job's box on a compute node uses the record.
- **C2. The box shares your terminal.** *Built 2026-12-10 (`_Relay` and
  `supervise` in `launch.py`; `test/cluster/terminal.py`). Differs from the
  text below in one point: the broker's order is unchanged, because the
  child is made by a small helper program, which is safe with threads.
  The D1 warning is not needed any more. Open: see `OPEN-ITEMS.md`.*
  walls starts Apptainer in its own
  session, on the terminal it was started from. On this host a program can
  put characters into its controlling terminal's input (`legacy_tiocsti`
  is 1): a box types a command and ends itself, and your shell runs it.
  Redirecting does not help: the box opens `/dev/tty` (reproduced by the
  reviewer with walls' flags, also with all of stdin, stdout and stderr
  redirected). Fix, for every start of Apptainer that runs code a box can
  write, which is `launch.supervise` (every box) and
  `provision.run_in_box` (`walls setup`, `walls claude install` and
  `update`: they source the box home's `.bashrc` and run its `claude`): the
  box gets a new session; each of its stdin, stdout and stderr that is a
  terminal is replaced by a pseudo-terminal of walls' own, which becomes
  the box's controlling terminal; the others are passed unchanged, so
  `walls -- cmd > file` stays exact; no descriptor of your terminal reaches
  the box. walls passes bytes, window size, signals and the exit code, and
  INT and QUIT when stdin is no terminal. With stdin piped and stdout a
  terminal (`x | walls -- less`), walls passes the keyboard to the
  pseudo-terminal, as the program would have read it from `/dev/tty`. When the box ends, walls restores
  the terminal's modes and discards pending input. The image probes
  (`glibc.py`, `broker.py`) get a new session too, the box's own set of
  flags, and run after the keyring call; so does `walls image pull` and
  `build` (`images.run`), with INT passed on and the pseudo-terminal for
  build (C6). The child must be made before the broker's threads start, or
  by a small helper program: setting up a session and its terminal in a
  child of a process with threads is not safe. walls in the background
  (`walls -- cmd &`) does not touch the terminal. The broker binds and
  listens before the child is made and starts its threads after, so the
  box never runs without its socket. The keyring call moves to the start of
  `run`, before the probes, so the host's `bash -ic` runs with the empty
  keyring too (stated). A job's box has no
  terminal. Until done: D1.
  Check: injection fails from an interactive box, with stdin piped, with
  stdout piped, with all three redirected, and through `walls claude
  update`, `walls claude install` and `walls setup` with a planted
  `.bashrc` in the box home, from a box with Slurm access, and from `walls
  image build`; Ctrl-C, window resize,
  piped input, exit codes and the stop-on-TERM runs of 2026-12-07 behave as
  before; walls killed with KILL (the terminal is left raw: B3 records it).
  Changed and stated: Ctrl-Z suspends the program in the box, not walls.
  Stays open: what the box prints reaches your terminal, so title and
  clipboard sequences work where the terminal allows them, and the
  terminal's answer to a query printed just before the box ends can arrive
  after the discard.
- **C3. Mounts that follow links a box made.** *Built 2026-12-10 in four
  commits (`walled.py`, `launch.py`, `broker.recheck_mounts`;
  `test/cluster/mounts.py`). Not done as written: the job case and the
  image-as-folder case were not run for real (see `OPEN-ITEMS.md`);
  `walls doctor` does not list `PATH` mounts under the home yet (D12).*
  - A host `PATH` entry is resolved through symbolic links and mounted
    read-only wherever it leads. Confirmed with `walls --dry-run`. A box
    replaces `<project>/env/bin` by a link to `~/.ssh`, and the next box
    reads the keys. Your shell has such an entry when you work in this
    repository (`.pixi/envs/default/bin`).
  - The same for `mounts.ro`, `mounts.rw`, `--ro`, `--rw` below a place a
    box can write: for `rw` the target becomes writable.
  - `/run/munge` is refused as a mount only when Slurm access is on.
  Fix: a `PATH` entry whose given or resolved path has a part in a place a
  box can write is mounted only if, from the first part that lies
  in such a place on, every step of resolving it and the result stay
  inside the outermost recorded folder that holds that part (links before
  it, such as your own `~/X` to a project folder, are followed as today);
  otherwise it is skipped with a warning. A mount the user asks for that is reached through
  a link in such a place is refused, with a message to give the real path:
  at launch for `--ro`, `--rw` and the folders given on the command line,
  and in `walls config set` and `add` for `mounts.ro`, `mounts.rw` and
  `--folder`, because the configuration stores the resolved path and the
  link that was there when the setting was made is gone by launch time.
  And at every launch: each configured mount, global or of the folder, that
  lies in a place a box can write must be its own real path, or the launch
  is refused; a folder that was real when it was configured and that a box
  later replaced by a link is otherwise followed (reproduced by the
  reviewer with `--dry-run`).
  The image: `--image PATH` and `image.default` can name any path, also one
  in a walled folder (`walls --image ./env.sif`), and no step looked at it.
  Apptainer takes a folder as an image, so a box that replaces the file by
  a link to a folder chooses the next box's root (reasoned by the reviewer
  from Apptainer's documentation; the step tries it first). The probes run
  the image before any check and with fewer flags, and a job starts it
  hours later. Fix: the image must be a regular file, its own real path,
  and not in a place a box can write; checked at launch, in `walls image
  use` and `walls config set image.default`, before each probe, and when a
  job starts (the image is in the job's stored command; the record is
  reachable from the compute node). The same rule for where `walls image
  pull` and `build` write. The message names `paths.images` as the place
  for images, and the documentation of `--image` says so. The Slurm enable check takes its places from the record too,
  also for the Slurm programs and the run folder (`TMPDIR`).
  Names: walls writes paths into Apptainer's `--bind` as they are, and
  Apptainer splits that value at `,` and reads `\` as an escape. A box
  that makes folders with such names inside its walled folder gets another
  host folder mounted read-write once that name is mounted, for example
  through a `PATH` entry linking to it (reproduced by the reviewer with
  walls' flags; I checked that `--ro "a,b"` reaches `--bind` unchanged).
  Fix: every path walls puts into `--bind` (source and, for
  `mounts.workdir` and `--workdir`, destination), `--home`, `--workdir`,
  `--pwd` or the scaffold is refused when it holds `,`, `:`, `\`, `"` or a
  control character,
  as given and as resolved: a `PATH` entry is skipped with a warning, the
  walled folder and asked-for mounts fail with a message that says which
  character. The same in `walls config set` and `add`, and in the job's
  check, which can then split the stored `source:destination:mode` exactly
  (a stored mount that does not split fails the job). A value for `--env`
  with such a character is handed over in Apptainer's environment instead
  (`APPTAINERENV_NAME`, set by walls in the environment C4 builds), or the
  variable is left out with a warning; the launch is not refused for it.
  A mount the user asks for, and a `PATH` mount, is refused when it
  is, is inside, or contains `/run/munge`, `/run/slurm`, `/run/slurmctld`,
  `/run/slurmdbd` or `WALLS_HOME`, at every launch (no `scontrol` call for
  this; walls' own mounts from `WALLS_HOME` are not meant). The same for
  the walled folder itself and for the scratch root and box home when they
  are configured outside `WALLS_HOME`: `walls config set paths.*` refuses a
  value in a recorded folder; at launch the scratch folder and its `tmp`,
  `var_tmp` and `scaffold` parts must be their own real paths, and walls
  writes its files there without following a link. Where walls looks into
  the box home to see whether a mount would hide something, a link counts
  as content and is not followed.
  The check is the last thing before Apptainer starts, after `bash -ic`.
  A job's box starts hours later from the stored command: `job_run` checks
  every mount source again (it must still be its own real path) and leaves
  out one that is not, with a line in the job's log; for the walled folder
  and the mounts the user asked for, the job fails instead. To tell the two
  apart, this step adds the key to `spec.json` that names the `PATH` mounts
  (C19 then only uses it); a spec without the key is treated as all asked
  for. The job's own files under `TMPDIR` are taken by real path. The parent of a `PATH` folder: D12, and
  `walls doctor` lists every `PATH` mount under the home.
  Check, for real: a link in the walled folder, and one prepared in another
  walled folder; a link of the user's own that leads into a walled folder;
  the `,` and `\` names; `/run/munge` without Slurm access; the refusal in
  `walls config add`; a mount turned into a link after it was configured,
  and between `sbatch` and the job's start; the image as a link to a
  folder. And that the usual setups still work: an environment activated
  through a `~/X` link to a walled project; an
  activated project environment inside the walled folder, a pixi-global
  tool and `pixi run` in a box, a home that is itself reached through a
  link. Stays open: `walls` started in a subfolder that a box replaced by a
  link (it walls the target); a link put in place between the check and
  Apptainer's own resolving of the path.
- **C4. What walls hands to programs on the host.** *Built 2026-12-10
  (`hostenv.py`; `test/cluster/hostprograms.py`). The proxy variables are
  still handed to the box's Apptainer until D7 is decided. Not run for
  real: `walls push`, a job's box, `walls image pull` (see
  `OPEN-ITEMS.md`).*
  - walls runs `bash -ic` at every start (it reads your `~/.bashrc`, and
    that runs programs by name), `git` in `walls push` (which runs `ssh`,
    credential helpers, `gpg`), `unshare`, and an editor in `walls config
    edit`, all found through the host `PATH` and all given the whole
    environment. Only `apptainer` is kept from a place a box can write.
  - Apptainer gets the whole environment too. `APPTAINER_BIND` adds mounts
    that `--dry-run`, `walls doctor` and every check know nothing of
    (reproduced by the reviewer). A job's box is started the same way on
    the compute node, where a site's job prolog could set it.
  Fix: one function builds the environment of every host child from a list
  of what is allowed, as the broker does for Slurm commands: `HOME`,
  `USER`, `LOGNAME`, `SHELL`, the locale, `TERM`, `TZ`, `TMPDIR`,
  `XDG_CONFIG_HOME`, and a `PATH` without entries in a place a box can
  write; for git also `SSH_AUTH_SOCK`, `GIT_SSL_CAINFO`, the askpass
  variables, `GPG_TTY`, `DISPLAY`, `XDG_RUNTIME_DIR` and
  `DBUS_SESSION_BUS_ADDRESS` (credential helpers and signing need them);
  for an editor `DISPLAY` and `WAYLAND_DISPLAY`; the proxy
  variables for git and for `walls image pull` and `build`, but not for the
  Apptainer that starts a box, unless D7 says so (today they reach every
  box: Apptainer lets them through `--cleanenv`, as the reviewer saw; the
  entry in `OPEN-ITEMS.md` said the opposite and is corrected). A variable on the list whose value points into
  such a place is left out. A program is refused when its path is in such
  a place, in the sense of the header (every step of resolving it). Of Apptainer's
  variables: `APPTAINER_CACHEDIR`, `APPTAINER_TMPDIR` and, for `walls image
  pull` and `build` only, `APPTAINER_DOCKER_*`; one that points into a place
  a box can write is refused. `walls doctor` names what was left out, and
  the documentation says that `APPTAINERENV_*` no longer reaches a box
  (`shell.env_pass` is the way; walls hands those over itself, see C3).
  The editor of `walls config edit` is started by walls itself, not by the
  library that does it today (it would look up `vim` and `nano` through the
  `PATH` on its own), with a working folder outside the walled folder.
  `unshare` is given `/usr/bin/true`, not `true`. Where the container
  program is `singularity`, the hand-over of C3 uses its prefix.
  `walls doctor` says when `~/.bashrc`, `~/.gitconfig`, `~/.config/git` or
  `~/.ssh/config` resolve into a place a box can write (a walled dotfiles
  repository). One
  lookup for every program; `EDITOR` and `VISUAL` go through it. `bash -ic`
  runs with that environment and a working folder outside the walled
  folder; stated in the documentation: a prompt or alias that depends on a
  left-out variable or `PATH` entry comes out differently.
  The places: `launch.py` (the box, `unshare`), `provision.py` (two),
  `glibc.py`, `broker.py` (the probe; and `job_run`, which must replace
  itself with `os.execve` and the built environment), `images.py`,
  `shellenv.py`, `push.py` (two), `cli.py` (`click.edit`).
  Check for real: a planted `bash`, `git`, `ssh`, `unshare`, an editor, and
  a program named in a test `.bashrc` are not run; `APPTAINER_BIND` has no
  effect, in a box and in a job's box, and neither have `APPTAINER_BINDPATH`
  and `SINGULARITY_BIND`; `GIT_SSH_COMMAND` does not reach
  git; the same with the programs planted in another walled folder than
  the one launched in; with `EDITOR` unset, a planted `which`, `vim` and
  `nano` are not run; planted `squashfuse` and `fuse-overlayfs` are not run by Apptainer; `walls image pull` still uses `APPTAINER_CACHEDIR` (S1 needs it).
- **C5. walls installed where a box can write.** *Built 2026-12-10
  (`selfcheck.py`; `test/cluster/selfinstall.py`). The setting is
  `install.allow_writable`. The Slurm enable check keeps its own look at
  the same paths. Not run: real pixi global, conda and `pip --user`
  installs of this version.* A plain launch does not
  look; only Slurm access does. Refuse a launch, with a setting to
  override, when `sys.executable` (as started and resolved), the script
  walls was started as, `sys.prefix`, `sys.base_prefix`, the walls package
  or any `sys.path` entry (relative ones taken from the starting folder)
  lies in a place a box can write, or a read-write mount lies inside one of
  them. The usual installs (pixi global, conda, `pip --user`) are not
  touched. Stated in the documentation: walls run from a project's own
  environment is refused in every folder once that project has been
  walled. The check runs at every start of a box, `walls setup` and `walls
  claude install` included, and takes over that part of the Slurm enable
  check. The unit tests run walls with the repository on the module path:
  they switch the check off through the override, and test the check
  itself separately.
  Check: walls from the environment of B started in A is refused; walls
  from pixi global, a conda environment and `pip --user` starts;
  `PYTHONPATH=<B>/src walls` in A is refused; a read-write mount inside the
  installation is refused at a plain launch. One
  case the check cannot close and the documentation must name: `python -m
  walls` puts the current folder, the walled one, first on the module path,
  and a planted module there runs before any check; the same for a
  `PYTHONPATH` entry in a walled folder. walls makes the check before it
  imports anything outside Python's standard library, and refuses when it
  finds the current folder on its module path; that stops a planted
  `click`, not a planted module of the standard library's name.
- **C6. `walls image build` runs the definition file on the host.** *Built
  2026-12-10 (`deffile.py`; flags `--allow-box-file` and
  `--allow-box-sources`). No finished real build was seen (see
  `OPEN-ITEMS.md`).* Every
  part of an Apptainer definition is host code. `%setup` runs outside any
  container. `%post` runs with your `/tmp` (your tmux and ssh-agent
  sockets), your processes and your terminal (reproduced by both reviewers
  with `apptainer build`). The header alone is enough: `Bootstrap:
  localimage` with `From: ~/.ssh` copies the keys into the image, where the
  next box reads them. walls passes any path on. An agent that writes
  `env.def` and asks you to build it is the expected request. Fix: a
  definition file in a place a box can write is refused. With a flag, walls
  prints the whole file (control characters made visible), says that
  building it equals running a program the box wrote, and asks. Refused
  even with the flag: a bootstrap other than a registry (`docker`, `oras`,
  `library`), a local `From:`, and `%setup`, `%pre`, `%files`, `%appfiles`;
  matched without regard to case, on every header line and every stage
  (Apptainer takes the later of two equal keys), and a header value with
  `{{` is refused. All of this only for a definition file in a place a box
  can write. For your own definition file elsewhere: each source of
  `%files` and `%appfiles` and each local `From:`, taken from the folder
  the build runs in, is refused when it is in a place a box can write,
  unless a flag is given after walls has listed them (a box that replaces
  `environment.yml` by a link to a key file gets the key copied into the
  image). A file that is not a definition is refused: `apptainer build`
  also takes an image in that position.
  Check: each refused header and section, in upper case and in a second
  stage; the question; your own definition with a source in a walled
  folder; a definition outside with sources outside is built as today. The build
  runs in a new session without your terminal (C2). The README's "Files a
  box has written" names the case.

## E. Tidy `OPEN-ITEMS.md`

- **E1.** Done in the working tree: the holes of the reviews are listed.
- **E2.** Move the records of what was run to a new `TESTED.md`. Keep the
  open clauses, one line each, with the step of this plan.
- **E3.** A section "Cannot be checked here", with the unit test that stands
  in for each: Slurm versions other than 25.11; a controller that answers
  late by itself; a real submit filter; munge or `auth/slurm` at another
  path; `--userns` on a setuid Apptainer; the keyring call on machine types
  other than `x86_64`; a real Kerberos ticket; that the broker's Slurm
  commands run with an empty session keyring.
- **E4.** After D8: the limits stated in the documentation leave the list
  (all clauses of "what is left out", the one-line `scontrol` output and the
  `--wait` polling interval among them; the front end without an equally
  safe box).
- **E5.** Delete "Module name". Correct `SLURM-PLAN.md` section 8 (the lock
  has a timeout now).

## A. Fix now

- **A1. `pixi run test`:** done (`PYTHONPATH=src` in the task).
- **A2. "Tests that need a folder outside `/tmp`":** does not reproduce (the
  three tests pass with pytest's folder under `/tmp`). Once more with
  `TMPDIR=/tmp`; if they pass, delete the entry.
- **A3. The unexplained hang:** done (`faulthandler_timeout = 120` in the
  pytest settings). The entry stays until 2027-01-10.
- **A4. Python 3.9 and 3.10:** two pixi environments without the default
  feature (python, pytest, click, tomli, tomli-w, git), a task `test-all`.
- **A5. `tomli` in the conda recipe:** delete the entry as harmless.
- **A6. `fetch.fsckObjects` in `walls push`,** and git's own reason shown
  when a fetch is refused (today it would read "is there such a branch?").
- **A7.** A missing image file is reported as "an image without perl".
- **A8. `walls push` shows less than is pushed** (found in rounds 4 and 5,
  reproduced by the reviewers). When the branch is new on the remote and
  `origin/HEAD` gives no common commit (also when `origin/HEAD` was never
  set, which happens silently when the remote was empty at `--setup`), the
  files and the "acts by itself" warning are taken from a difference
  against the parent of one commit, chosen by commit date, which a box
  sets. A history built for it hid a `.github/workflows` file: the summary
  showed 2 files and no warning. The commit count was right, and it still
  needs your "y". Fix: the base is never chosen by date. Files and warnings
  are the union of the difference between the tip and every boundary
  commit (the commits the remote already has that the new ones start from;
  the empty tree when there is none), and of the paths of every new commit
  against each of its parents, merges included (a list of the commits'
  paths alone is not enough: git prints none for a merge), a first commit
  against the empty tree; when the branch exists on the remote, the
  difference from its commit there stays in the union, and when it is new,
  the difference from the common commit with `origin/HEAD`, as today. Names are printed
  with control characters made visible. Tests: both reviewers' histories,
  with and without `origin/HEAD`; a branch moved forward over another
  remote branch; a new branch that is another remote branch plus one
  commit; a history with a new first commit. The help says
  "shows the commits and files" while only a summary is printed: print the
  files, or correct the help.
- **A9. `walls doctor`, the launch warnings and `--dry-run` print names a
  box chose** (programs and folders on the `PATH`) without making control
  characters visible.
- **A10. `--no-requeue` on every submission.** The cluster requeues jobs
  after a node failure, and a requeued job runs its time limit again
  without being counted. A job that finds itself restarted
  (`SLURM_RESTART_COUNT`) refuses to run: that covers jobs already pending
  and a requeue by hand. Check: `scontrol show job` gives `Requeue=0`; a
  running test job that is requeued by hand from the host prints the
  refusal and exits 1; and
  `scontrol show config` for exit codes that make Slurm requeue a job,
  which a box could otherwise produce.

## B. Run for real

Under the rules of S. B5 first.

**B1. Limits**
- Two walled folders with different limits side by side.
- The full lock wait of 7 minutes, with walls stopped (STOP) while holding
  the lock, held open by the late-answering `sbatch` stand-in.
- A box across midnight UTC (01:00 local), unattended.
- walls 0.3.4 and this version on one ledger at once.
- A job submitted by this version and started by 0.3.4: submitted held by a
  dependency, then `v0.3.4` checked out at that same path (S3).
- With stand-ins in `slurm.bin_dir`: the read-back stopping a job (a
  stand-in that submits a longer time limit); `sbatch` that cannot be
  started; a job folder that cannot be written; a job id that cannot be
  recorded; a claim that can be neither made nor read; `squeue` failing for
  some minutes under `sbatch --wait`.
- A held heterogeneous job from outside any box, then counting and
  submitting from a box. A job without `TMPDIR`.
- The stored day ahead of the clock; nine connections at once; the broker
  killed after an `sbatch` request was sent (client exits 74).
- gwf targets with `--qos` and `--gres`.
- Known behaviour, moved to the documentation: a given-up job that Slurm
  takes late stays pending until the next submission; `walls-limits` shows
  the user's totals over all folders.

**B2. The fixes of the third Slurm review**, from a box against a real
broker: `broker.log` bounded under a flood; a `--wait` client that sends
bytes; a job whose `.bashrc` keeps the wrapper log open; control characters
in `walls slurm log` and `jobs`; a job name with a line break; a read-write
mount inside the installation and a run folder inside a mount (refused); an
unreadable `submissions.json`; `walls-job-log 12_1` against task 10.

**B3. Signals and ending a box**
- From a front-end box: KILL and STOP to walls and to each of the broker's
  children at the moment that matters (`squeue` in the count and in the
  read-back, `sbatch` after the controller took the job, `scancel`); STOP
  walls, then TERM from the host. Does each fail closed? Decides D3, D10.
- What such a box reads in `/proc/<pid>/cmdline` of your processes, and
  whether it reaches host SysV and POSIX IPC. Whether a box can write your
  cgroup's control files (looked at with a throwaway process of the test).
- `tmux` and `screen`: window closed, server killed (S4).
- A daemonised process in such a box; a box process named like
  Apptainer's own helper (`squashfuse`), which the stop on TERM passes
  over; walls killed with KILL.

**B4. Boxes and images** (S1)
- `walls setup` from nothing, a plain `walls image pull`, an interactive
  shell (prompt, aliases, mirrored host prompt) through a pseudo-terminal,
  on `universal-linux` and on `ubuntu`.
- On a compute node with a private process namespace, on both images:
  `walls setup`, `walls claude install`, `workdir = host`, host `PATH` by
  default.
- The `ubuntu` image: `walls claude install`, `walls doctor`, `--host-path`.
- An older image (`docker://ubuntu:20.04`): launch warning, `walls doctor`.
- The move into `~/.walls` under a throwaway `HOME`: one file system, NFS
  to `/tmp`, with a box running, with `WALLS_HOME` set.
- A deep path outside the home, if a writable folder outside `/home`
  exists (named in the script and removed by it); else unit-tested.
- The keyring warning: a wrapper that refuses only the "join session
  keyring" operation with an error. (A filter on the whole call would also
  stop the box's own reads and prove nothing.)
- The images without `MIME::Base64` (24.04, 26.04, 27.04): a job to its end,
  a box on a compute node.

**B5. Proxy.** Compute node and front end: `env | grep -i proxy` on the host
and in a box, `curl` direct and through the proxy.

**B6. Your own listeners** (after D13). List your abstract sockets and
`localhost` listeners with their processes, on the front end and a compute
node; from a box, connect to each without sending. One that accepts and
whose secret is absent, or readable by the box (a command line, a `PATH`
mount), goes to the top of the second part of C.

**B7. A box without network, feasibility.** `--net --network none` with
`--userns`, with and without `--pid`: is `lo` up; does a relay over a unix
socket in a node-local run folder work (`curl https://api.anthropic.com`
through it); after D13, which hosts and ports the proxy accepts.

**B8. `walls push`** against a local bare repository (S4): Git LFS,
submodules, a linked worktree, a `.git` that is a file or a link. Each
works or is refused saying why. Old git is not made to work, see C11.

## C, second part

- **C7. A bound on the ELF reader** (`walls doctor` reads programs from
  `PATH` folders, also box-written ones; the section table and each section
  are read without a limit). Small; before C20 widens its use.
- **C8. The Slurm enable check, the rest.** Besides the fixed socket folders
  of C3: `socket=` from `AuthInfo` when present, looked up once when Slurm
  access is on and kept. The templates that are used are the ones checked.
  Stated as remaining: Apptainer resolves mount sources again at start, and
  a job starts hours later on another node.
- **C9. Jobs of another ledger.** A job is of this ledger when its working
  folder, by real path, is this ledger's `jobs/N` (the broker submits with
  that folder and does not pass on a box's `--chdir`; `squeue` gives it as
  `%Z`; the comment stays the last field and stays `walls:N`, so 0.3.4
  keeps counting). Used for: ghosts and their cancelling, the folder of a
  job without `jobid`, pruning, and which jobs `scancel` may touch. Jobs of
  other ledgers still count for the user cap. Check: two `WALLS_HOME`s for
  real, and one ledger reached through a link.
- **C10. Read-back** (after D2). The runner gets a timeout argument (its
  test stand-ins change with it). "Finished, or not known to Slurm" passes,
  as today, told apart from a failing `squeue` by its message. Only a
  failing `squeue` is retried. Stopped with the claim obtained: nothing ran,
  `later`, and the submission stays counted. Claim already `started` and
  the job could not be read: answered as a normal submission, with a
  warning on stderr that the limits could not be checked. Claim `started`
  and the job read and over a limit: cancelled, `unknown` as today. The new
  rows go into the table of `LIMITS-PLAN.md` 3.2. Check: the stand-in runs
  of B1 again.
- **C11. `walls push` hardening.** Refuse git older than 2.45.1 or an
  unpatched point release, with a setting to override for a distribution's
  patched git (older ones may run a command named by the walled repository
  during the fetch; from the reviewer's memory of git's notes, to be
  checked against them), and set `GIT_NO_LAZY_FETCH=1`. Refuse unless
  `.git` is a real folder and `commondir` and `objects/info/alternates` are
  absent or stay inside the walled folder, and no link under `.git`
  (`objects`, `refs`, `packed-refs`) leads out of it; a linked worktree is
  refused.
  What B8 finds for LFS and submodules, never running `git` or `git-lfs`
  with the walled repository as its repository. A `walls doctor` line for
  hooks and for config keys that run commands, read without git
  (`core.hooksPath`, `include`, no `*.sample`), valid only until the next
  box write.
- **C12. After B3, B4:** what D3, D10 and D11 decide.
- **C13. A box without network, the small part** (after D6, B7):
  `apptainer.network = none`; job boxes per D6(b); `walls doctor` names
  your own listeners on this host.
- **C14. `scancel`, `scontrol show job`, `walls-job-log` per folder** (after
  D4). Exit 1 with text, as these commands refuse today. With it, decided
  in D4: `squeue --json`, `squeue -o %Z` and `sacct -o SubmitLine,WorkDir`
  show a box the submit line and working folder of all your jobs, which
  `scontrol show job` hides.
- **C15. `env` of finished jobs** (after D5). The names go to a new file
  `env.names` and `env` is emptied; a job that starts and finds `env.names`
  (requeued by hand after it was over) refuses to run and says why. Only
  when the job id is known, is not live, the number is not among the live
  numbers, and the live list was read; arrays when no task is live. Done at
  a box start or `walls slurm prune`; the help says so.
- **C16. A warning for host `PATH` folders a box can write** (what C3 and C4
  leave: your own shell runs them). From the host `PATH` itself. A line at
  launch and in `walls doctor` that does not make `doctor` fail.
- **C17. Broker robustness.** One deadline for a whole request and its
  script, not applied to `--wait` or the lock wait; an upper bound on
  `sacct` and `squeue --json` output; a job always makes its work folder
  and its variables file with fresh names inside `TMPDIR` (with a shared
  `TMPDIR` such as `/tmp` the fixed names of today are shared between jobs
  and can be made by another user first; this cluster has a `TMPDIR` per
  job); such a folder is removed when the job ends.
- **C18. Proxy** (after D7, B5), also for job boxes: host-side values in the
  job's spec.
- **C19. Host `PATH` folders missing on the compute node.** With the key of
  C3 in `spec.json` (its `version` stays 1; it names the `PATH` mounts the
  user did not also ask for), a job's box leaves out those that are
  missing, with a line in the job's log. Every other missing mount still fails the job.
- **C20. glibc.** The launch warning reuses what `walls doctor` reads, kept
  per image and keyed on the `PATH` entries and their change times; files in
  a place a box can write are never read at launch. Check: an image with
  glibc 2.34 on this host. Shared libraries: `walls doctor --libs` runs the
  loader's listing in a box, never on the host. Report only.
- **C21. Small things decided in D8 and D9:** `TZ` into boxes and into the
  job's spec; a pinned tag for the `ubuntu` image.
- **C22. The network relay** (after D6): a plan of its own with review. It
  must cover job boxes (no walls process is their parent, so `sbatch --wrap`
  gives a box its network back unless jobs are handled); the socket in a
  per-box run folder on node-local storage; a target fixed by the host's
  configuration; hosts without a proxy. Like C2, it needs walls to stay
  beside the box for its whole life.

- **C23. Parents of `PATH` folders only when named** (D12). A new setting
  lists the folders whose `bin` entry gets its parent mounted (default
  `~/.pixi`). Every other `PATH` entry is mounted by itself. To settle
  while building: an environment's `bin` (conda, a pixi project's
  `.pixi/envs/*`) does not work without its `lib`, so either the setting
  takes patterns, or an environment is recognised by its `conda-meta`
  folder; the launch names each `PATH` entry whose parent was left out, and
  `walls doctor` lists them with the line to add. Job boxes follow the same
  rule (`path_mounts` in the spec). Check: a real box with `~/.cargo/bin`
  on the `PATH` cannot read `~/.cargo/credentials.toml`; pixi global tools
  and the project's environment still run.

## What stays open after all of this

E3. The front end without a private process namespace, with D3's answer.
That a box can plant files in the walled folder which your own shell or
tools later run: documented, with `walls push` and C16's warning. `walls`
started in a folder a box turned into a link, and a link made between
walls' check and Apptainer's start. Folders walled under another
`WALLS_HOME`, or moved or copied since. The warning list of `walls push` is
a short list of names and cannot be complete (other CI files, a `Makefile`,
task files, a submodule moved to another commit). `python -m walls` in a walled
folder. Title and clipboard sequences a box prints. The network, if D6(c) is
"no". Shared libraries are reported, not checked at launch.

## Review history

- **Round 1 (2026-12-10), two reviewers, about 20 major findings, all
  taken.** Host programs run by name; walls' own Python unchecked at a plain
  launch; the network last and partly filed as uncheckable; two ledgers
  cancelling each other's jobs; test runs sharing the real image folder and
  tmux server; steps resting on wrong claims; read-back and `env` removal
  that would have stopped good jobs; clauses dropped and decisions taken
  silently.
- **Round 2, two reviewers, 10 major findings, all taken.** New escapes:
  the shared terminal (C2), mounts through links a box made (C3),
  `APPTAINER_BIND` and the `PATH` given to children (C4), `walls config
  edit`. In the plan: the keyring test could not test its question (B4,
  D11); `GIT_CONFIG_GLOBAL` does not protect `walls push` tests (S4); test
  jobs use up the real box's allowance (S6); `unknown` for a running job
  would make gwf run it twice; probing things outside the test setup
  (S7). Checked by me: `legacy_tiocsti` is 1 here, and `walls --dry-run`
  mounts the target of a linked `PATH` entry.
- **Round 3, two reviewers, 7 major findings, all taken.** In the fixes:
  the terminal fix missed `walls setup` and `walls claude install`, and
  redirected output (the box opens `/dev/tty`); "a place a box can write"
  was worked out per launch and could be got round from another walled
  folder (C1); dropping every `APPTAINER*` variable broke the cache folder
  the test rules rely on and missed the job's box; one mount rule would
  have broken pixi-global tools in a box (D12); the install check fires for
  `python -m walls`, which the test harness used (S3, C5). New escape:
  `walls image build` runs a definition file's `%setup` on the host (C6).
- **Round 4, two reviewers, 4 major findings, all taken.** In the fixes:
  showing three sections of a definition file is not enough, the whole
  file is host code (C6); mounts stored by `walls config` are already
  resolved, so the link check must run there too (C3); a job's box replays
  the stored mounts later and must check them again (C3). New: `walls
  push` can be made to show fewer files than it pushes (A8).
- **Round 5, two reviewers, 3 major findings, all taken.** A configured
  mount that a box turns into a link after it was configured (C3); names
  with `,` and `\` that make Apptainer mount other folders (C3, new);
  the first fix for `walls push` could itself be got round with a merge
  commit (A8). The second reviewer was stopped by the model's safeguards
  near the end of its report; what it had delivered is used, and nothing
  in the repository was changed by it (checked).
- **Round 6, two reviewers.** The first found no major issue and judged
  the plan fit to execute. The second, reviewing the fixes as designs,
  found 4, all taken: no step checked the image path (C3); looking at a
  path as given and as resolved misses links in between (header); your own
  definition file that copies from a walled folder (C6); the checks of C3
  to C5 would have passed with a fix that knows only the launch at hand
  (checks added to C1, C3 to C6).
- **Round 7, two reviewers, no major finding.** One checked the plan
  against the code and this machine (fit to execute). The other went
  through all host-side code file by file, listing every program start,
  every read of a path a box can write, and every value handed to
  Apptainer, git or Slurm: each maps to a step or to "What stays open".
  Their minor points are taken in version 8: the wording of the `PATH`
  rule (it would have skipped environments reached through your own `~/X`
  links), the scratch root and box home when configured outside
  `WALLS_HOME`, an allow-list for `extra_args`, more seeding sources, and
  checks that would have passed with a fix on one call site only.
