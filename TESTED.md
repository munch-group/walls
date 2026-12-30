# What has been run for real

Records of checks that started real boxes or submitted real jobs, newest
first. What is still untested is in `OPEN-ITEMS.md`; the scripts are in
`test/cluster/`. The records that were kept in `OPEN-ITEMS.md` until
2026-12-11 are in the last section, "Earlier records".

## 2026-12-23: name and email for git in a box (`git.identity`, branch `git-identity`)

By the user, on a compute node with the branch installed in an environment of
its own; the outcomes as the user reported them. A commit in a new repository
in a box carried the name and email of the host's git settings, and after
`git config user.name` in that repository the name set there. At first the
project's name did not count: `GIT_AUTHOR_*` and `GIT_COMMITTER_*`, exported
in the host's `.bashrc` as the workaround of before, were still handed to the
box, and git puts them above every setting. Without them it was as described.

By Claude, in a box of walls 0.4.26 on a compute node with Slurm access and
`github.read = public`: a commit from a Slurm job (14399310) carried the
user's name, and after `git config user.name` in the repository that one.
`git ls-remote` of a public repository over https worked with every git
there, also the two from pixi (2.49.0): no certificate error with
`GIT_CONFIG_SYSTEM` set. A git from conda itself was not tried.

## 2026-12-23: the claim and the lock across hosts, again (`test/cluster/race.sh`)

By Claude, from the same box, the box's node in the place of the front end.
Three runs of 300 folders with chance in the moment of each attempt: every
folder had one winner, its text in the claim and no other file, and each of
the three processes won between 84 and 123. Two runs were on two hosts, the
last on three (cn-1004, cn-1050, cn-1059). The lock held in the job was
refused to the other host, naming the holder, and given after the release.
A run before these, without the chance, had one winner for all 300.

## 2026-12-23: `github.read = public` through the relay, against real GitHub (branch `github-read-public`)

By Claude, inside a box of walls 0.4.24 that had the GitHub hosts on its
list: the branch, installed in an environment of its own, started its relay
(`relay.start`) in there, which went to GitHub through the box's own proxy.
No box was started with the new version, and there was no GitHub login.

- Worked: git's shallow and full clone (86 MiB, `git fsck` clean), a clone
  by the SSH form, fetch and pull; raw files, also by redirect; release
  assets with curl (whole, a range, resumed, `releases/latest`, by the API),
  a 129 MB installer with the digest GitHub publishes; archives; `gh api`;
  `pip download` of `git+https://` and of a release wheel; Python's
  `urllib`; Node 24's `fetch`; `conda search`. Every release download was
  redirected to `release-assets.githubusercontent.com`.
- Refused, with the reason: a push, an issue, a gist, code search,
  `gh repo view`, `gh api user`, `gh release download` (it needs a login), a
  repository that does not exist (GitHub answers the same for a private
  one), an asset address GitHub had not given, hosts off the list, and
  domain fronting through `raw.` and `release-assets.`, both ways.
- The log held only the refusals that were meant.
- The commands of section 2 that are refused by themselves, and the menu in
  a terminal (tmux) with a stand-in for `gh`: public, own, the list, off,
  and the network screen's refusal. The first screen took 0.2 s there.

By the user, on a compute node with the branch installed in an environment
of its own, in real boxes (the outcomes as the user reported them):

- `github.read = list`: `gh api`, `gh release view` and `gh release download`
  of the private `munch-group/ghtest`, and its `README.md` from
  `raw.githubusercontent.com`, which takes the login walls sends. The same
  file at `github.com/.../raw/main/` was a 404 at first; with the redirect to
  `raw.` (commit 271dd39) it is read. The release file at
  `github.com/.../releases/download/` is a 404.
- `github.read = public`, started with the `gh` login hidden: the box starts,
  a clone works, `gh repo view` is refused, and Claude Code starts and answers.
- `walls permissions` with the user's own `gh` login: the first screen, public
  to the list (asked first, with No preselected), and `github.com` refused on
  the list of hosts. Afterwards the settings of before were put back and the
  released walls started a box with them.

Found and fixed: with `public` and another network than the relay, adding a
GitHub host was refused with "a box would not start", though it starts.

## 2026-12-23: read-only GitHub against real GitHub (`github.read`, walls 0.4.24)

By hand on the cluster, after `git-read-only-tests.md`, with a private
repository of an organization (`munch-group/ghtest`, cloned over SSH) and
`github.read = list`. The outcomes are those the user reported; the output
was kept only where it is quoted here.

- Sections 1 and 2 (the setup, and boxes that must not start): as described.
- Section 3 (what the box is given): as described. The CA names the GitHub
  hosts it is limited to; the command in the instructions cut the third off.
- Section 4 (reads): all worked: git's fetch, pull and clone, `gh`'s reads
  of the repository, pull requests and issues, `gh api`, an archive.
  With `github.read = own` the organization's repository was refused, as
  designed.
- Section 5 (writes): all refused.
- Section 6 (scope): a repository outside the list was refused for
  `gh api`. With `github.public` on, `git fetch` of the private repository,
  taken off the list, was asked for without the login, and GitHub refused it.
- Section 7 (domain fronting): `raw.githubusercontent.com`, on the list,
  gave GitHub Pages' "Site not found" page both ways, not the API. The
  certificate was accepted for `api.github.com`, so it is GitHub's routing
  that stops this, not TLS.
- Section 8 (a job): none of the variables, and `git fetch` ended with
  "Could not resolve hostname github.com".

Found, and changed after these runs (unit tests only so far): refusals that
did not say which setting to change, `gh api --jq` failing on a refusal in
plain text, "could not read Username" for a private repository with
`github.public` on, and `walls net log --summary` offering the `github`
preset while `github.read` is on.

## 2026-12-12: a box with the network relay (step 4 of the relay's plan)

`python test/cluster/relay.py DIR` on a compute node (which reaches the
internet through the site's proxy only), with `WALLS_UNFINISHED_RELAY=1`,
`apptainer.network = relay` and `api.anthropic.com:443` as the only entry
of `network.allow`. A listener of the script's own stood on the host's
`127.0.0.1`.

- `walls doctor`: "boxes reach only api.anthropic.com:443, through the
  proxy of this host; the box of a job has no network".
- From the box, `curl https://api.anthropic.com/v1/models` got that host's
  answer (401, no key). The box had the six proxy variables pointing at
  `127.0.0.1:3128`, `/walls/net/run` with `relay.sock` and nothing else,
  and `/walls/net/bin` with `walls-net`.
- Refused: `github.com:443` (403), port 8443 of the allowed host (403),
  plain http to the allowed host (405), an IP address (403).
- The host's own listener was not reached: not directly (connection
  refused in the box's own loopback), not through the relay (curl could not
  connect), and `curl --noproxy '*'` to the allowed host could not resolve
  its name. Connections that reached the listener: 0.
- An interactive box on a pseudo-terminal: prompt, a typed command, exit.
- With Slurm access: the box reached the allowed host, and its job
  (12690519) had no proxy variable, no `/walls/net`, could not resolve the
  allowed host, and could not resolve the site's proxy.
- walls killed with KILL: the relay process and the box were gone a few
  seconds later; the relay's folder in the temporary folder stayed.

Found by the run and changed: a job of a relay box was handed the box's
proxy variables, which pointed at a relay it does not have; they stay in
the box now. Not run: Claude Code itself under the relay (it needs the
owner's login), the direct path without a site proxy (a relay box needs a
process namespace of its own, which the front end here does not give),
and a name on the list that resolves to an address of the host (unit tests
only).

Run again the same day after the fixes of the hostile review of the relay
(the folder outside every mount, addresses that carry another, the
accepting that goes on, bytes of the target behind the proxy's answer) and
with the setting on offer without a switch: the same seven results, no
connection to the host's listener.

Claude Code under the relay, by the owner with the installed 0.4.4
(2026-12-12): with `api.anthropic.com:443` as the only entry of
`network.allow`, `srun --pty walls -- claude` on a compute node started,
answered a prompt normally and did not ask for a login; `curl` to
`https://github.com` from inside it was refused ("CONNECT tunnel failed,
response 403"). With `github.com:443` added to the list,
`walls -- git ls-remote https://github.com/munch-group/walls HEAD` on a
compute node printed the commit of `HEAD` (dc3cd2d, the release commit of
0.4.4). Not tried: the direct path on a host without a proxy.

The log of refusals (`walls net log`), same day, `test/cluster/relay.py`
on a compute node with the check added: after the box's four refused
requests the log named `github.com:443`, `api.anthropic.com:8443` and
`160.79.104.10:443` with 403, and the plain http request with 405 and no
target, each once, with the walled folder; the host that was reached was
not in it. The other seven results as before.

## 2026-12-12: `sbatch --group FILE` from a box (group-submission.md)

`python test/cluster/group.py DIR` on a compute node through `srun`.

- A group of an array of two tasks and a job with `--dependency=afterok:%1`,
  the script in a subfolder and the group file with a space in its name:
  two ids came back (12666121, 12666122), neither job was held afterwards,
  the second showed `afterok:12666121_*`, and its output held both tasks'
  lines. The count of submissions rose by two.
- A second line over `slurm.max_time`: "refused (never) ... line 2 of the
  group", exit 77, nothing submitted or counted.
- Five lines where four jobs are allowed: "refused (later)", exit 75,
  nothing submitted or counted.
- A second line that Slurm rejects ("Invalid feature specification"): the
  first line's job (12666148) was stopped, no job of the group was in the
  queue afterwards, no output file was written, the third line was never
  submitted, and the count rose by one.
- `--test-only --group`: "to start at" for each line, exit 0, nothing
  submitted or counted.

Unit tests only: a release that fails or releases half, a line Slurm does
not answer, the read-back stopping a group, and a group left held by a
broker that died (given up by the next count after 30 minutes).

Run again on 2026-12-12 after the fixes of the review (jobs 12666831,
12666832): the same five results. A run in between failed three cases
because 13 jobs of the owner's own boxes were running, and they count
toward the cap for all boxes; the script now sets `slurm.user_max_jobs`
high in its own configuration. Unit tests only, added by the review: a
stand-in id typed by the box, walls failing on a later line, a job that
exists but is not recorded, a job that cannot be read back, a count
running during a group, and an old mark on a released job.

Second review, same day. `python test/cluster/held.py` on the front end
(jobs 12670754, 12670755): a held job, and a held job with
`--dependency=afterok:` on it, both show reason `JobHeldUser` and
priority 0 at once, after 5 and after 90 seconds; `scontrol release` by
their owner releases both, after which the priority is 52834 and the
reasons are `None` and `Dependency`. walls asks for the priority (0 is
held), in one `squeue` call for all jobs with an old mark.
`test/cluster/group.py` run again after these fixes (12671467, 12671468):
the same five results.

walls killed between submitting and releasing a group:
`python test/cluster/deadbroker.py DIR` on a compute node, 35 minutes. A
stand-in `scontrol` (through `slurm.bin_dir`) stopped at `release`, and
walls was killed there with KILL.

- The two jobs of the group (12678136, 12678137, the second with
  `afterok:%1`) existed, pending with `JobHeldUser` and priority 0, with
  their marks and no claim; `walls-limits` in another box went from
  `jobs_left=4` to `jobs_left=2`.
- After 15 minutes: the same.
- After 31 minutes a `walls-limits` gave both up (claims `abandoned`) and
  showed `jobs_left=4`; Slurm still listed them, held.
- The next `sbatch` from a box cancelled both; neither script had run.

A first attempt put the stand-in on `PATH`, where walls does not look
for the Slurm commands; that group ran to its end as any group does.

## 2026-12-12: everything once more, before 0.4.2

Source files as of commit `a5c41d5` (`cc43929` is the last that changed
`src/`). `pixi run test-all`: 809 passed (3.13), 808 passed and 1 skipped
(3.9, 3.10). On compute nodes, one script after the other:

| Script | Result |
|---|---|
| `group.py`, walls from a wheel installed into a fresh environment (the wheel holds the same files as `src/walls`) | holds, 5 of 5 |
| `group.py`, walls from the source tree | holds, 5 of 5 |
| `review3.py noflood` | holds, 8 of 8 |
| `limits.py` (all cases but `midnight` and `mixed`) | holds, 10 of 10; the lock case in a run of its own |
| `ending.py DIR pid` | nothing left after TERM, HUP, KILL, tmux and screen closed or killed |
| `images.py` | holds, 16 of 16; `walls doctor` after a setup from nothing shows no failure |
| `held.py` (front end) | as before: `JobHeldUser`, priority 0, released by the owner |

Two things on the way, neither in walls:

- The first run of `review3.py` and `limits.py` was refused at most
  submissions with "4 job(s) from all your boxes are pending or running
  ... slurm.user_max_jobs = 4": jobs of the owner's own boxes were running
  and count toward the cap for all boxes. Both scripts now set
  `slurm.user_max_jobs` high in their own configuration, as `group.py`
  does.
- The lock case of `limits.py` failed once on its second half: walls,
  stopped for seven minutes, was continued while the stand-in `sbatch`
  was still waiting, took it for an `sbatch` that did not answer within
  two minutes, and gave the job up ("it is safe to submit again"; the job
  did not run). That is right for what it saw. The case now lets the
  stand-in end before walls is continued, as a real `sbatch` has long
  done, and holds (12685208). The same script passed this case on
  2026-12-11; why it did then is not known.

## 2026-12-12: a box across midnight UTC (plan B1)

`python test/cluster/limits.py DIR midnight` as a batch job of its own
(12614097, 8 h 59 min on a compute node). One box submitted a held job on
2026-12-11, slept until 00:03 UTC and looked again.

- Before midnight `walls-limits` showed `submissions_today=1`,
  `submissions_left=19`; after it, in the same box, `submissions_today=0`,
  `submissions_left=20`. The held job still counted as live (`live_jobs=1`).
- A submission after midnight was taken, and `submissions.json` then held
  the date 2026-12-12 with a count of 1.
- The script cancelled its two test jobs at the end; none was left.

## 2026-12-11: the fixes of the third Slurm review, from a box (plan B2)

`python test/cluster/review3.py DIR` on a compute node, twice. The first
run stopped in its first case at my time limit of 25 minutes: a refused
request takes about a second in a box here. By then `broker.log` had been
rotated once at 1 MiB (`broker.log.1`, 1048608 bytes) and held 182 lines
more; no third file. The second run left the flood out (`noflood`):

- `squeue` with an escape sequence in an option: refused, exit 1. A job
  name with a line break: "refused (never)", 77. `walls slurm log` and
  `walls slurm jobs` printed no escape or bell character.
- An array of tasks 1 and 10: `walls-job-log ID` shows two task logs,
  `walls-job-log ID_1` one, without the header of the other.
- `submissions.json` unreadable: "refused (later)", 75, nothing submitted.
- `--rw` on the folder walls runs from, with Slurm access: refused.
- `TMPDIR` and `XDG_RUNTIME_DIR` inside the walled folder: the box started,
  its Slurm commands answered, and nothing was put into that folder.
- `sbatch --wait` with 200 kB piped into it: waited, exit 0.
- A job whose `.bashrc` in the box home leaves a `sleep 120` behind:
  the job ended and `sbatch --wait` returned 0 within 100 seconds.

## 2026-12-11: the Slurm limits in real boxes (plan B1)

`python test/cluster/limits.py DIR [CASE ...]` on compute nodes through
`srun`, with stand-ins for the Slurm commands in `slurm.bin_dir` that call
the real ones. Three runs: all cases; `mixed` in a ledger of its own;
`folders nofolder longer` again after two corrections.

| case | result |
|---|---|
| two walled folders, `max_jobs` 1 and 2, submitting at once | one and two jobs taken, the next refused (75) in each; `walls-limits` shows the folder's and the user's numbers |
| the stored day ahead of the clock, 19 of 20 counted | the date and count are kept; one more taken, the next refused |
| nine requests at once | eight answered, one "refused (later): too many Slurm requests at once" |
| `sbatch` cannot be started | refused, no job folder left |
| the job folder cannot be written | first run: "internal error in the Slurm broker", exit 1, nothing submitted. Now a refusal (75); run again |
| Slurm gives a longer time limit (30 minutes for 5) | "refused (never) ... It was stopped before it ran"; no job left (12614086) |
| `squeue` failing for two minutes under `sbatch --wait` | the wait went on and returned 0 |
| a held heterogeneous job from outside any box | the box counted and submitted as usual |
| walls killed after `sbatch` took the job, before the answer | the client exits 74 with "not known whether a job was submitted"; the job exists, and the next box counts it as live |
| walls stopped (STOP) while its broker holds the lock | a second box waited 422 s, then "refused (later) ... locked by process N on HOST for over 420 seconds"; the first went on after CONT |
| walls 0.3.4 and this version on one ledger at once, two submissions each | four jobs, ledger numbers 960001 to 960004, a count of 4; 0.3.4 does not write its folder into the per-folder counts |

In the first run the stand-in put `--hold` and the longer time limit after
walls' own script, where `sbatch` takes them as the script's arguments: the
jobs of that run were not held, and the longer-limit case showed nothing.
The stand-in now puts them in front; the three cases named above were run
again with it, the others were not.

Not run: a job id that cannot be recorded, a claim that can be neither made
nor read, a job without `TMPDIR`, gwf targets with `--qos` and `--gres`.
The box across midnight UTC ran as a batch job of its own; see the record
of 2026-12-12 above.

## 2026-12-11: what plan steps C2 to C6 left untried (plan B9)

`python test/cluster/untried.py DIR` on a compute node through `srun`, and
its part `srunpty` from the front end. Four short test jobs and one
interactive job.

- `walls -- cmd &` from a script on a pseudo-terminal ran to its end and
  was not stopped.
- A box with Slurm access started from a pseudo-terminal: `sbatch` and
  `squeue` answered at the prompt, `exit` ended it with 0.
- `srun --pty walls` from the front end (job 12613947): prompt, a typed
  command, `exit`. `tty` in the box says `/dev/console`.
- A read-only mount turned into a link to another folder between `sbatch`
  and the job's start (the job held by a dependency): the job failed
  without running, its output file stayed empty, and `walls-job-log` has
  "was a folder when the job was submitted and is now a link or gone".
- `APPTAINER_BIND` and an `APPTAINERENV_` variable set where walls was
  started: nothing of them in the box or in its job.
- `shell.env_pass` with the value `one,two=three:/four five`: arrived whole.
- `walls image build` of a two-line definition (`docker://ubuntu:22.04`)
  outside every wall: built in 7 seconds, and a box of it ran.
- `--allow-box-file` through a pseudo-terminal for a definition inside the
  walled folder: shown, asked, built to its end.

Two first tries failed for reasons outside walls and were changed: a build
on top of the 3 GB test image was killed for memory at 12 GB, and an
`alpine` base cannot run Apptainer's fakeroot program.

Not run, and listed in `OPEN-ITEMS.md`: the record written from two hosts
at once; the image as a link to a folder; a home reached through a link;
`walls push` with a planted `git` and `ssh`, a credential helper and a
signing program; `walls config edit` without `EDITOR`; walls installed
with `pip --user` or into a virtual environment in a walled folder.

## 2026-12-11: a job submitted by one version and started by another (plans B10, B1)

`python test/cluster/upgrade.py DIR OLD_SRC NEW_SRC` on a compute node, in
both directions, with the sources of `v0.3.4` and of this version copied to
one path in turn (a job's start script holds the resolved path of the code
that submitted it). Two test jobs per run.

- Submitted by 0.3.4, started by this version (12613523): COMPLETED, its
  output written, and its record got the `claim` and `started.job` files
  of this version. The old record has no `path_mounts`, `box_folder` or
  `allow_shared_keyring` key. `walls slurm jobs` of this version listed
  both jobs.
- Submitted by this version, started by 0.3.4 (12613552): COMPLETED, its
  output written; `walls slurm jobs` of 0.3.4 listed both jobs.
- 0.3.4 on a configuration with `apptainer.network`: "unknown key", it does
  not start.

The boxes ran with `--no-host-path` and the image outside every wall. Not
tried: an old job with host `PATH` mounts of which one is gone, an old job
whose image is in a walled folder, and the first launch of this version on
a copy of a much used old ledger. A first run with a link in place of the
copies started the job with the code that had submitted it and showed
nothing.

## 2026-12-11: setup from nothing, pulls, an interactive shell, an older image, the keyring (plan B4)

`python test/cluster/images.py DIR` on a compute node through `srun`, in a
`WALLS_HOME` that did not exist, with Apptainer's cache in the job's
`TMPDIR` and downloads through the site's proxy. No folder of an older
walls existed under the real `HOME`. One test job (12612817).

- `walls setup --yes` from nothing took 49 seconds: folders, the default
  image (297 MiB, the pinned `ubuntu26.04` tag exists) and Claude Code.
  `walls claude update` ran.
- In a box of that image: `claude --version` answered, the release was
  26.04, the zone CET, and `pixi` from the host `PATH` ran.
- `walls doctor` had one FAIL line: `~/.local/bin` on the host `PATH` is
  skipped, because it would hide the box home's own `.local/bin`. That is a
  line a user with the usual setup gets; it is in `OPEN-ITEMS.md` now.
- An interactive shell on a pseudo-terminal, in the default image and in
  the universal-linux image: the prompt came, a typed command ran, `exit`
  ended it with 0.
- A job from a box of the default image ran to its end (`sbatch --wait`).
  The image's perl has `MIME::Base64`, other than the plan assumed.
- `walls image pull docker://ubuntu:20.04 --name old`: a box of it started
  (glibc 2.31 against the host's 2.34) with the general glibc warning.
  `walls doctor` then found all 185 host programs able to run with 2.31,
  and the next launch had no glibc warning (plan C20).
- With a stand-in that refuses only the keyring call (an `LD_PRELOAD`
  library for walls' own process): no box started; with
  `launch.allow_shared_keyring` it started with the warning.
- From a box with a keyring of its own: the session keyring listed 0 keys
  (1 on the host), the user keyring 0 (0 on the host too).
- Under a `HOME` of the script's own, `walls setup --no-image --no-claude`
  moved `~/.config/walls`, `~/claude-home`, `~/claude-work` and the old
  images folder into `~/.walls`, and the moved configuration was in use.

Three of the script's checks printed FAIL because they expected what the
plan assumed (no `MIME::Base64`, programs that need a newer glibc, no FAIL
line in doctor). The script was corrected afterwards and not run again.

## 2026-12-11: the guard ends a box whose walls was killed (plan C12)

`python test/cluster/ending.py DIR` on the front end and, with `pid`, on a
compute node through `srun`; the same cases as in B3 below, all of them.

| walls ended by | front end, shared processes | compute node, own namespace |
|---|---|---|
| TERM, HUP | the daemon | nothing |
| KILL | the daemon (before the guard: everything) | nothing (before: everything) |
| `tmux` and `screen`, window closed or server killed | the daemon | nothing |

"The daemon" is the sleep started with `setsid` from a parent that then
ended; the B3 run of the `tmux` and `screen` cases was made before that
sleep was added to the script. No guard process was left on the front end
after the run. On the compute node walls ended with 129 after a TERM in
this run (143 in B3): the box gets TERM and a hang-up at once, and walls
reports the one that ended the box's first process.

## 2026-12-11: `walls push` with LFS, a submodule, a worktree and a linked `.git` (plan B8, C11)

`python test/cluster/pushkinds.py DIR` on the front end, git 2.49.0,
git-lfs 3.6.1. Local bare repositories as remotes, a `HOME` and
`XDG_CONFIG_HOME` of the script's own, no `SSH_AUTH_SOCK`; the installed
walls had the same checksum before and after. 8 checks, all held:

- A plain repository was pushed.
- Git LFS: the branch arrived with the pointer file; the remote held no LFS
  object. `.gitattributes` was listed among the files a tool acts on.
- A submodule: the branch arrived with the submodule's commit id, also one
  that exists only in the walled folder; `.gitmodules` was listed. From
  inside the submodule's folder the push was refused (".git is a file").
- A linked worktree: refused from the worktree, and its branch was pushed
  from the repository it belongs to.
- A `.git` that is a link to another repository: refused, and nothing
  arrived at the remote.

Not run: an old git (unit test with a stand-in), and a real remote.

## 2026-12-18: `walls push` carries the commits of a submodule

`python test/cluster/pushkinds.py DIR` on the front end, git 2.52.0, with
the same own `HOME` and local bare repositories as above; the installed
walls had the same checksum before and after. 11 checks, all held. The
submodule checks replace the one of 2026-12-11:

- Without a push clone for the submodule, the branch was pushed, the
  submodule was named with the command that sets it up, and its remote
  stayed where it was.
- From inside the submodule's folder the push was refused, naming
  `--submodule`.
- After `walls push --setup URL --submodule lib`, a push sent the
  submodule's new commit to its remote and then the branch. The
  submodule's settings had been pointed at another repository and hooks
  planted in its git folder: that repository stayed empty and no hook ran.
- A second push found nothing to push.

Not run: a real remote, a submodule inside a submodule, a submodule on
a branch other than the default (unit test only).

## 2026-12-11: the user's own listeners (plan B6)

`python test/cluster/listeners.py DIR` on the front end and, through `srun`,
on a compute node. Process numbers, program names and ports only.

| Host | Own TCP or abstract listeners | Own unix sockets that are files | Of other users, not touched |
|---|---|---|---|
| front end | 1: pid 3373290, `claude`, port 35001 | 8 | 2054 |
| compute node | 1: pid 3986606, `python`, port 40969 | 6 | 135 |

Both listeners belong to this session's own process tree and were not
connected to, so no connection was made at all. Neither holds an argument
that looks like a secret. The result says what was listening at that
moment, not what a box can reach on another day; `walls doctor` now prints
the same list (`network:` line, seen on the front end).

## 2026-12-11: a box handles its own folder's jobs and sees no command or folder (plan C14)

`python test/cluster/perfolder.py DIR` on a compute node through `srun`, one
`WALLS_HOME` with two walled folders, ledger numbers from 950000, one test
job (three minutes of `sleep`), cancelled by its own box at the end. 19
checks, all held:

- The box of the other folder could not cancel the job, show it with
  `scontrol`, or read its log ("another walled folder").
- Refused in a box: `squeue -o` with `%o`, `%Z`, `%k` or `%all`, `squeue -O
  jobid,command`, `squeue --yaml`, `sacct -o` with `workdir`, `submitl`,
  `ALL` or `s`.
- Both boxes saw the job with `squeue --format=%i;%t` and `sacct
  --format=jobid,state` (the calls gwf makes), with the default format and
  with `-O jobid,state,timeleft`.
- `squeue --json` and `sacct --json` in both boxes held the job and none of
  the keys for command, working folder, comment, submit line, script or
  output paths, and no `meta`.
- The job's own box showed it, read its log and cancelled it.

Not run: gwf itself (it is not in the test image), and a job of walls 0.3.x
after the period (unit test).

## 2026-12-11: two ledgers of one user (plan C9)

`python test/cluster/twoledgers.py DIR_A DIR_B` on a compute node through
`srun`, two `WALLS_HOME`s of their own, both numbering from 960000, one job
each (12591922, 12591923), both with the comment `walls:960001`.

- The box of A could not cancel the job of B ("not a running or pending job
  submitted from a walls box"), and `walls-limits` in A showed one job of
  its own folder and two of the user.
- The box of A, with its `WALLS_HOME` given as a link to the same folder,
  cancelled A's job. B's job was still there, and the box of B cancelled it.

Not run for real: a job of the other ledger whose number is given up in
this one (it was cancelled as a ghost before; unit test
`test_a_job_of_another_ledger_is_not_taken_for_this_ledgers`).

## 2026-12-11: the read-back retries, then stops the job (plan C10)

`python test/cluster/signals.py DIR readback-kill readback-stop
readback-stop-all` on the front end, as in B3 below (a box that shares the
host's processes, stand-ins for the Slurm commands, held test jobs with
ledger numbers from 970000, cancelled by id).

- KILL or STOP to the first `squeue` of the read-back: walls asked again,
  and `sbatch` answered as usual.
- Every try held up: `sbatch` answered "later" (exit 75) after about a
  minute, "could not be checked against the limits ... stopped before it
  ran"; the job was cancelled and its folder holds the claim.

Not run for real: a job that has started when the read-back fails (unit
test).

## 2026-12-11: signals, ending a box, and what a box reaches of the host (plan B3)

Three scripts, each in a `WALLS_HOME` of its own. Before the runs no job
with a `walls:` comment was live. Test jobs were submitted held, with ledger
numbers from 970000, at most two live at once, and cancelled by id; at the
end none was left and no test process.

**`signals.py`, front end, a box with `--no-private-pid` and
`slurm.allow_shared_pid`.** `slurm.bin_dir` held stand-ins that call the
real commands and stop at one moment; the box then signalled that process,
or walls. In every case the box's `kill` succeeded.

| Signal from the box | What happened | Closed? |
|---|---|---|
| KILL or STOP to the `squeue` that counts the jobs | `sbatch` refused (`later`, exit 75; with STOP after the two minutes a command gets); nothing submitted | yes |
| KILL to `sbatch` after Slurm took the job | the box's `sbatch` failed (exit 247, no message); the job stayed in Slurm with no folder in the ledger and was not counted; released, it ended FAILED 1:0 without running its script | yes, the script never runs; the job is not counted |
| STOP to `sbatch` after Slurm took the job | given up after two minutes (`later`), and the job was cancelled | yes |
| KILL or STOP to the `squeue` of the read-back | `sbatch` answered as usual; the job was not checked against the limits as Slurm has it | no: the read-back is skipped (plan C10) |
| KILL or STOP to `scancel` | `scancel` failed (exit 247, or 124 "did not answer in time"); the job stayed | yes |
| KILL to walls, box idle | walls gone, the box went on to its end | see below |
| KILL to walls while `sbatch` waited | the box's `sbatch` said `unknown` (exit 74); the job stayed in Slurm with its folder but without an id or a claim, uncounted and without a read-back; the next box left it alone | no: one job per box can be submitted this way, checked before submission only |
| STOP to walls, then TERM from the host | nothing for as long as walls was stopped: the box ran on, its `sbatch` waited; after CONT walls ended the box (143) | the TERM waits for a CONT |

**`ending.py`, front end (shared processes) and a compute node (own
process namespace).** A box with four sleeps: an ordinary one, one after
`setsid`, a daemon whose parent has gone, one from a copy of `sleep` named
`squashfuse`. What was there 15 seconds after walls ended:

| walls ended by | front end, shared processes | compute node, own namespace |
|---|---|---|
| TERM, HUP | the daemon (and, before the fix below, the one named `squashfuse`) | nothing |
| KILL | everything: the box's shell and all four | everything, with Apptainer's `appinit` |
| `tmux` window closed, `tmux` server killed | nothing | nothing |
| `screen` window closed, `screen` server killed | nothing | nothing |

`tmux` ran as a server of its own (`-L`), `screen` with a `SCREENDIR` of its
own. Fixed after this run: walls never signals processes that go by the
name of one of Apptainer's helpers, so a box program called `squashfuse`
outlived TERM and HUP on the front end. Such processes are now killed once
the box is gone; rerun on the front end, the row above then shows the
daemon alone. The TERM row on the compute node was not rerun after the fix.

**`sharedhost.py`, both hosts.** Counts and yes or no only.

| | front end, shared processes | compute node, own namespace |
|---|---|---|
| the user's processes outside the box that it sees | 12 | none of the host's (1 of the box's own) |
| command lines it can read | all 12 | |
| of those, with an argument that looks like a secret | 2 (a crude pattern that long paths also match) | |
| environments it can read | none | |
| a host file read through `/proc/<pid>/root` of a host process | no (permission denied) | no |
| `ptrace_scope` | 2 | 2 |
| the host's SysV shared memory | visible | not visible |
| the host's POSIX shared memory (`/dev/shm`) | not visible | not visible |
| cgroup control files writable, at any level | none | none |
| a cgroup of its own below the box's | cannot be made | cannot be made |

Not run: the same on a host with `ptrace_scope` below 2, where a box that
shares the host's processes could be expected to read their environments.

## 2026-12-11: a job from a box already has the proxy (plan C18b, not needed)

`python test/cluster/proxyjob.py DIR` on a compute node through `srun`, a
`WALLS_HOME` of its own, ledger numbers from 995000, one job each: with
this version (job 12540446) and with the source of commit 2f8f9d6 (job
12540532). In both the job reached `https://api.anthropic.com` (404) and
had `http_proxy`, `https_proxy` and `HTTPS_PROXY` in its environment.

The plan had it that a job's box gets no proxy variables, and I had built
a way to carry them in the job's spec. The run with the earlier commit
showed that this was not needed: walls stores the variables the box has at
submission and gives them to the job's script. The code was taken out
again before it was committed.

## 2026-12-11: `apptainer.network = none` in a box and in its job (plan C13a)

`python test/cluster/nonetjob.py DIR` on a compute node through `srun` (job
12540204), a `WALLS_HOME` of its own, ledger numbers from 990000, account
`xy-drive`, two test jobs (12540205, 12540223). The address
`https://api.anthropic.com` was asked through the site's proxy, named on
the command line, by a box and by a job the box submitted.

- With the host's network: the box reached it (404), and so did its job.
- With `apptainer.network = none`: the box got no connection, `sbatch` and
  `squeue` in the box worked, and the job got no connection either.

Before the run no job with a `walls:` comment was live. Not run: `walls
claude install --with-network` (unit test), and the front end.

## 2026-12-11: a box without network, and a relay (plan B7, feasibility)

`python test/cluster/nonetwork.py DIR`, on the front end (with
`--no-private-pid`) and on a compute node through `srun` (job 12539943,
private process namespace; by hand before that also on a node with
`--no-private-pid`, jobs 12539918 and 12539919). Nothing of this is built
into walls; the box got `--net --network none` through
`apptainer.extra_args`.

- The box starts without root on both hosts, with and without a private
  process namespace. `lo` is up (a connection to `127.0.0.1` is refused,
  not unreachable). `https://api.anthropic.com` is not reached, directly or
  through the proxy variables: curl gives no connection. On the front end
  the same address is reached from a box with network.
- `/sys/class/net` in such a box still lists the host's interfaces (`/sys`
  is the host's); that says nothing about what the box can reach.
- A relay: a process on the host listens on a socket file in a folder of
  its own under `TMPDIR` and copies bytes to the site's proxy. In the box a
  few lines of Python listen on `127.0.0.1` and copy to the socket file,
  and curl uses that as its proxy. The address was reached (code 404), and
  directly it still was not. This worked with the folder mounted read-only
  and read-write, on both hosts.
- The proxy, asked from the compute node with one `CONNECT` each (decision
  D14(b)): `github.com:443` and `github.com:22` both "200 Connection
  established". So the proxy passes ssh to GitHub, and by that sign does
  not narrow where a box can go; a relay has to fix the target itself.

The first full run of the script printed FAIL for the first case on both
hosts because the check counted lines wrongly (two lines said "refused");
the values were the right ones. The check was corrected and the script
run again on the front end, where all three cases hold; it was not run
again on the node.

Not tried: the Slurm client of a box with `--network none` (it uses a
socket file too), a job's box, and `walls claude install` without network.

## 2026-12-11: the proxy on the front end and a compute node (plan B5)

`python test/cluster/proxy.py DIR`, on the front end (with
`--no-private-pid`) and on a compute node through `srun` (job 12539840).
One address was asked, `https://api.anthropic.com`; an answer with code 404
means it was reached. Allowed by decision D14(a).

| | front end | compute node |
|---|---|---|
| proxy variables on the host | `http_proxy`, `https_proxy`, `HTTPS_PROXY`, all `http://proxy-default:3128`, no login | the same |
| proxy variables in a box | the same three | the same three |
| direct, host and box | reached (404) | no connection |
| through the proxy, host and box | reached (404) | reached (404) |

So a compute node reaches the internet only through the proxy, the front
end also without it, and both have the same proxy variables. A box gets
them. (This record first said that a job from a box has no proxy and no
network on its node. That was an assumption and it was wrong; see the run
of plan C18b above.)

## 2026-12-11: time zone in a box (plan C21)

Front end, by hand, a `WALLS_HOME` of its own, `TZ` not set in the shell:
in a box `TZ` is `Europe/Copenhagen` (where `/etc/localtime` leads) and
`date +%Z` gives CET, as on the host. Not run: a job's box (it is started
from the same stored command), and an image without time zone files.
The registry lists the tag `ubuntu26.04` of the base image (asked on this
day); a pull of it by walls was not run.

## 2026-12-11: a proxy login is not passed into a box (plan C18a)

Front end, by hand, a `WALLS_HOME` of its own: `walls --no-private-pid --
bash -c ...` started with made-up values `https_proxy=http://user:...@127.0.0.1:9`,
`ALL_PROXY=tok@127.0.0.1:9` and `HTTP_PROXY=http://127.0.0.1:9`. In the box
neither login was in the environment, `HTTP_PROXY` was. walls warned once
and named the two variables, not their values. Not run: on a compute node,
and through `shell.env_pass` (unit tests).

## 2026-12-11: no Slurm access in a box that shares the host's processes (plan C25)

`python test/cluster/sharedpid.py DIR frontend` on the front end and
`... DIR node` on a compute node through `srun` (job 12539678), each with a
`WALLS_HOME` of its own and Slurm access on. No job was submitted; the box
only ran `squeue`.

Front end (no private process namespace there):
- `walls --no-private-pid -- ...`: refused before any box, naming
  `slurm.allow_shared_pid`. The dry run refuses the same way.
- With `--no-slurm` the box starts and has no `squeue`.
- The setting is refused for one folder and taken with `--global`. With it
  the box starts, `squeue` works in it, the box is in the host's process
  namespace (`pid:[4026531836]`, the same as walls' own), and walls warns.

Compute node:
- The probe found a namespace of its own, the box started with Slurm
  access, `squeue` worked, and the box's namespace (`pid:[4026537683]`)
  differed from the host's.
- The dry run says that the measurement happens at a real start.

Not run: a site that makes Apptainer ignore `--pid` (unit test with a
stand-in).

## 2026-12-11: parents of `PATH` folders only when named (plan C23)

`python test/cluster/pathparents.py DIR`, a `WALLS_HOME` of its own, on the
front end (with `--no-private-pid`) and on a compute node through `srun`
(job 12539375). A stand-in for a tool under the home: `DIR/tool/bin` with a
program on the `PATH`, and `DIR/tool/secret` beside it. Nothing was made in
the real home. All ten cases held on both hosts:

- Not named: the program runs in the box, `tool/secret` does not exist
  there. The launch names the entry that came without its folder, once; a
  second start does not repeat it. `walls doctor` lists it with the command
  that names the folder.
- `walls config add path.parents` for one folder is refused; with
  `--global` it is taken.
- Named: `tool/secret` is readable in the box, and the folder is read-only.
- The usual setup: `pixi --version` from `~/.pixi/bin` runs in the box, and
  `pixi init` with `pixi run echo` works in the walled folder.

Not run: a conda installation outside the walled folder (none on this
host), and a job's box (it uses the same stored command).

## 2026-12-11: a job from a box is not requeued (plan A10)

`python test/cluster/requeue.py DIR`, a `WALLS_HOME` of its own, ledger
numbers from 970000, account `xy-drive`. A box on a compute node (through
`srun`) submitted one job that notes each of its runs in a file and sleeps.
From the front end:

- `scontrol show job`: `Requeue=0` (jobs 12538872 and 12538922; the
  cluster's default is `JobRequeue=1`).
- `scontrol requeue` of the running job: refused, "Requested operation is
  presently disabled for job".
- The job's file held one run. The job folder held the marker
  `started.job`. Both jobs were cancelled by id afterwards.

So a second start could not be made to happen here, and the refusal of a
second start (`started_before`) stays unit-tested. Before the runs no job
with a `walls:` comment was live. The first run of the script stopped early
because a file written on the node was not visible on the front end yet;
the script waits for it now. In its second run the script set the ledger
number back to 970000, so that job reused the folder `jobs/970001`; it no
longer does.

## 2026-12-11: Python 3.9 and 3.10 (plan A4)

Cluster front end, pixi environments `py39` (Python 3.9.23) and `py310`
(3.10.22), which hold only python, pytest, click, tomli, tomli-w and git.

- `pixi run -e py39 pytest test/` and the same for `py310`: 552 passed, 1
  skipped on each (the skipped test needs `python -P`, which exists from
  3.11).
- The start check, which the unit tests switch off, in an empty folder with
  a `WALLS_HOME` of its own: `python -m walls --version` with the source
  tree on `PYTHONPATH` is refused with exit code 2 on both ("the current
  folder is on Python's module path"). The safe form for these versions,
  `python -I -c` with a line that puts the absolute `src` path first, runs
  and prints the version.

`pixi run test-all` runs the default environment and both of these.

## 2026-12-10: a box with Slurm access after plan steps C2 to C6

Compute node `cn-1041` through `srun` (no terminal), a `WALLS_HOME` of its
own with `slurm/last-job-number` set to 960000, account `xy-drive`,
`APPTAINER_BIND=/etc:/mnt/secret` in walls' environment.

`walls -- bash inbox.sh` with Slurm access on: the box submitted one job
with `sbatch` (Slurm job 12489569, ledger number 960001), waited for it
with `squeue`, and read its output. The job ran in its own box on the
node ("job-ran on cn-1041 BOX=proj"), `/mnt/secret` did not exist there,
and it had no terminal. Slurm lists the job as FAILED with exit code 1: the
script's last command was `tty`, which returns 1 without a terminal, so that
is the script's own result. The box ended with exit code 0. So the broker
beside the new way of starting the box, the job's second look at its
mounts and image, and the built environment for the job's Apptainer work
together. Not covered by this run: the same from a terminal (the broker's
threads beside the pseudo-terminal), and a mount that changes before the
job starts.

## 2026-12-10: `walls image build` and definition files (plan C6)

Cluster front end, a `WALLS_HOME` of its own, by hand:

- `walls image build env.def --name x` with `env.def` in a walled folder:
  refused, no build started.
- The same with `--allow-box-file` and a `%setup` section: refused, names
  the line; the file `%setup` would have made did not appear.
- An own definition outside (`Bootstrap: localimage` from the test image,
  a `%post` that writes a file): accepted, Apptainer ran `%post`
  ("Running post scriptlet"), and my nine-minute limit stopped it while it
  wrote the 3 GB image. No finished image. walls' copy of the definition
  in `WALLS_HOME/build` was removed and no process was left. A first try
  with Apptainer's temporary folder in the home failed with "Disk quota
  exceeded".

Everything else of this step is covered by unit tests only
(`test/test_deffile.py`).

## 2026-12-10: walls installed where a box can write (plan C5)

Cluster front end (`--no-private-pid`), a `WALLS_HOME` of its own, real
boxes. A copy of walls' source in a walled folder B stands for "walls
installed in B's environment".

    test/cluster/setup.sh DIR
    python test/cluster/selfinstall.py DIR --no-private-pid

- walls from outside starts a box in B and in A.
- walls from B's copy, started in A: refused before any box; `--version`
  from there still runs.
- `--rw <walls' own source folder>`: refused.
- `python -m walls` in A with a `click.py` planted in A: refused with exit
  code 2 and the planted module was not imported.
- With `install.allow_writable = true`, walls from B's copy starts a box.

The code before this step started a box in every one of these cases (it
had no such check outside Slurm access); that was not run again.

## 2026-12-10: host programs and their environment (plan C4)

Cluster front end (`--no-private-pid`) and compute node `cn-1045` (through
`srun`). Apptainer 1.6.0. A `WALLS_HOME` of its own per run, walls from the
source tree, and a home of the test's own for `bash -ic` (its `.bashrc`
runs a program by name).

    test/cluster/setup.sh DIR
    python test/cluster/hostprograms.py DIR [--no-private-pid]
    WALLS_SRC=<source at ef5d946> python test/cluster/hostprograms.py DIR2 --no-private-pid   # before the fix

Programs named `bash`, `unshare`, `git`, `ssh`, `true`, `squashfuse`,
`fuse-overlayfs`, `fusermount`, `vim`, `nano`, `which` and others are
planted in `env/bin` of the walled folder, and of another walled folder,
and that folder is put first on `PATH`. Each leaves a marker when run.

| Case | Before the fix | With the fix |
|---|---|---|
| a box started with `--aliases` | the planted `bash` ran on the host | nothing planted ran; the aliases came from the real bash |
| walls testing for a private process namespace | the planted `unshare` ran | nothing planted ran |
| `walls config edit`, `EDITOR` naming a planted program | it ran | refused, nothing ran |
| `walls config edit`, an editor outside | started | started |
| `APPTAINER_BIND`, `APPTAINER_BINDPATH`, `SINGULARITY_BIND`, `APPTAINERENV_*` set | the folder was mounted in the box / the variable set | no effect |
| `walls doctor` with `APPTAINER_BIND` set | silent | names it, and the `PATH` entry that is not used |

The same whether the programs were planted in the folder launched in or in
another walled folder. On the compute node all cases hold as well (there
walls does run `unshare`, the real one). With the fix, an ordinary box
starts with `TERM` passed in, and the terminal check of C2 and the
interactive checks (`usual.py`) give the same results as before.

Not run: see "Host programs and their environment" in `OPEN-ITEMS.md`.

## 2026-12-10: mount rules (plan C3)

Cluster front end (`--no-private-pid`), Apptainer 1.6.0, a `WALLS_HOME` of
its own per run, walls from the source tree.

    test/cluster/setup.sh DIR
    python test/cluster/mounts.py DIR --no-private-pid
    WALLS_SRC=<source at db4585f> python test/cluster/mounts.py DIR2 --no-private-pid   # before the fix

The script makes a "secret" folder beside the walled folder, prepares what
a box could prepare, starts a real box and looks from inside.

| Case | Before the fix | With the fix |
|---|---|---|
| `PATH` entry in the walled folder linked to the secret | the box read the secret | entry skipped with a warning; secret not visible |
| the same link prepared in another walled folder | the box read the secret | skipped; not visible |
| `PATH` entry named `x,<secret>` | Apptainer split the mount at the comma and tried to mount the secret at another path (with this name it then failed to start) | entry skipped; box starts; secret not writable |
| `--ro /run/munge` without Slurm access | mounted | refused |
| `walls config add mounts.ro <link a box made>` | stored the target | refused, names the real path |
| `walls --rw <link a box made>` | mounted read-write | refused |
| a configured read-write mount later made a link | the box wrote into the secret | launch refused |
| `--image` naming a path in the walled folder | started | refused, names the images folder |

Still working, before and after: an environment inside the walled folder
and a tool folder outside it on the box `PATH`; an environment reached
through a link of the user's own to the project; a box started with my
whole `PATH` (pixi global tools; `pixi --version` ran in the box) with no
entry skipped by the new rules.

Not run: see the entry "Mount rules" in `OPEN-ITEMS.md`.

## 2026-12-10: the box's own terminal (plan C2)

Cluster front end `fe-open-02` (`--no-private-pid`) and compute node
`cn-1040` (through `srun`, private process namespace). Apptainer 1.6.0,
`/proc/sys/dev/tty/legacy_tiocsti` is 1. A `WALLS_HOME` of its own with a copy
of the `linux-noble` image; walls run from the source tree.

    test/cluster/setup.sh DIR
    python test/cluster/terminal.py DIR --no-private-pid          # front end
    srun -A xy-drive ... python test/cluster/terminal.py DIR      # compute node
    WALLS_SRC=<source at 5e56437> python test/cluster/terminal.py DIR ...   # the code before the fix

A program in the box tries to put `echo INJECTED` into the input of every
terminal it can reach (its standard streams and `/dev/tty`). Afterwards the
script reads what is waiting in the input of the terminal walls ran on.

| Case | Before the fix | With the fix |
|---|---|---|
| interactive, all three streams on the terminal | the text was waiting in the input | nothing |
| output redirected (`walls -- cmd > file`) | the text was waiting | nothing |
| input piped (`x | walls -- cmd`) | the text was waiting | nothing |
| all three redirected (only `/dev/tty` left) | the text was waiting | nothing; the box has no terminal (`/dev/tty`: ENXIO) |
| `walls claude update` with a `.bashrc` a box wrote | the text was waiting | nothing |

The same on both hosts. With the fix the box's terminal is another one
(`/dev/console` in the box) and what it "types" is its own input.

Ordinary use, with a real box on the front end, driven through a
pseudo-terminal by a script: exit code of a command (7); bytes piped in and
out unchanged, a zero byte included; 3 MB of output through a pipe; an
interactive shell with the right window size (40 x 120), a resize passed on
(25 x 77), Ctrl-C ending a `sleep` with 130, Ctrl-Z stopping `cat` with job
control working, `exit 3` returned as 3; TERM and HUP to walls with a
command running ended the box (walls returned 129 within a few seconds); a
shell that exits with a background job behaves as before the fix.

## 2026-12-10: the record of what boxes can write (plan C1)

Unit tests only, and a read of the real `~/.walls` without writing: seeding
would record `/home/kmt/phasic`; the scratch folders identify
`/home/kmt/walls` and `/faststorage/project/baboons_v3_calling` for paths
inside them.

## Earlier records (moved from OPEN-ITEMS.md on 2026-12-11)

These records were kept in `OPEN-ITEMS.md` until step E2 of
`OPEN-ITEMS-PLAN.md`. They are in the order they had there, one entry per
item, in the words they had there. What is still open for each item stayed
in `OPEN-ITEMS.md`. An entry marked "removed" has nothing open any more and
is no longer in that file.

### Interactive box and `walls setup`

On the cluster (Apptainer 1.5.5, `universal-linux` image) these work: `walls
doctor`, `walls --dry-run`, `walls claude install`, and a non-interactive
launch (`walls --host-path -- true`), which also shows that the
`/walls/bashrc` mount point works there. For the prompt mirrored from the
host (`shell.prompt = host`), reading the host's `PS1` was run for real, but
the result was not looked at in an interactive box.

### The `ubuntu` default image

`docker://mcr.microsoft.com/devcontainers/base:ubuntu` (298 MB as a `.sif`;
Ubuntu 26.04.1, glibc 2.43 when pulled on 2026-12-04) was pulled by hand on
the cluster front end, and a non-interactive box on it (`walls
--no-private-pid --image ... -- claude --version`) ran an already installed
Claude Code. The `walls setup` prompt and the plain `walls image pull` are
covered only by unit tests with a stand-in for Apptainer. The tag follows
the newest Ubuntu LTS, so the image changes when a new one is released.

### Move into `~/.walls`

`walls setup` moves the files of an earlier version (`~/claude-home`,
`~/claude-work`, `~/.config/walls`, `~/.local/share/walls/images`) into
`~/.walls`. Covered by unit tests only: it has not been run on a real
install.

### glibc check against an older image

The launch warning and the `walls doctor` list were only run for real
against an image whose glibc (2.39) is newer than the host's (2.34), where
there is nothing to report. The case with an older image is covered by unit
tests and by faking the remembered image version, not by a real older image.

### glibc launch warning on hosts with backported symbols

The launch warning compares the host's glibc version with the image's. RHEL
9 reports 2.34 but some of its programs (`/usr/bin/cc`) ask for `GLIBC_2.35`
symbols. `walls doctor` reads each program and is not affected.

### Host PATH on by default (since 2026-12-04)

`path.mount_host_path` now defaults to `true`. Checked only by the unit
tests and by `walls --dry-run` on the cluster front end.

### `mounts.workdir = host` (the default since 2026-12-04)

Mounting the walled folder at its own host path (so `$PWD` matches inside
and outside) was checked by hand on the cluster front end with
`--no-private-pid`, both for a project directly under the home and for a
deep path (`~/a/b/proj`): `$PWD` and `getcwd()` report the real path, the
folder is read-write, the scaffolded parent folders are read-only (a write
there fails with "Read-only file system" instead of vanishing on exit),
writes into the folder persist, and nothing leaks to the host or is left in
the box home folder (then `~/claude-home`, now `~/.walls/home`). A deep path
outside the home (e.g. `/scratch/...`) is covered only by unit tests, since
such a top-level directory cannot be created here without root.

### Empty session keyring for a box (since 2026-12-07)

Checked for real on a cluster compute node: a key put in the host shell's
session keyring, or in the persistent keyring linked from it, was readable
from a box of walls 0.3.1 and not from a box started from the patched
source. A real Kerberos ticket was not tried (the cluster has no realm
configured). The `keyctl` call number is looked up per machine type; only
`x86_64` was run.

### Tests that need a folder outside `/tmp`

`test_host_path_entries_inside_the_walled_folder`,
`test_workdir_default_is_the_host_path` and
`test_workdir_host_scaffolds_deep_path` fail where pytest's temporary folder
is under `/tmp` (seen on the cluster on 2026-12-07, before any change of
that day): the walled folder then "lives under the system directory /tmp"
and is refused.

### Slurm access from a box (`slurm.enabled`): what has been run for real (removed)

2026-12-07, Slurm 25.11, boxes on a front end with `--no-private-pid` unless
said otherwise, jobs on compute nodes.

*Submitting:* a script file, `--wrap`, a script with arguments with spaces,
the box's exported environment, `--output`/`--error` patterns,
`SLURM_SUBMIT_DIR`, exit codes, an array (`--wait` returns the highest exit
code of its tasks), bytes that are not UTF-8 in a script and in a variable,
a job with extra read-only and read-write mounts (reads the first, cannot
write it, writes the second). A job's box has a private process namespace,
no host paths, no Slurm access, and holds no descriptor of Slurm's log
outside the box.

*Limits:* the live-job limit, also with two boxes submitting at the same
time (exactly 4 of 8 accepted); the daily limit; the read-back check, run by
hand against a real held job with limits below and above it (time, CPUs,
memory).

*Other commands:* `squeue` (plain and gwf's form), `sinfo`, `sacct`, `sbatch
--test-only`, `sbatch --wait` (exit code; interrupted: the job runs on),
`scancel` (the script's TERM trap runs), `scontrol show job` for a job and
for an array, `walls-job-log`, and the refusals (unknown option, over a
limit, a job not from a box, another user's jobs, arguments with line
breaks).

*Your other jobs:* a held array of 100 tasks submitted outside any box did
not disturb counting or submitting.

*Box on a compute node* (through `srun`, private process namespace): Slurm
commands, `sbatch --wait`, and nothing of the enclosing job's `SLURM_*` in
the box or the submitted job.

*Interactive box with walls as its parent* (through a pseudo-terminal): a
Slurm command, Ctrl-C ends the command and not the box, the exit code comes
through, the run folder is removed.

*Installations:* `WALLS_HOME` set elsewhere; walls in a virtual environment;
`slurm.bin_dir` pointing at another folder and at a missing one; an image
without perl (refused with the reason).

*On the host:* `walls slurm jobs`, `walls slurm log`, `walls slurm prune`,
pruning when a box starts, the `walls doctor` line.

### gwf through the broker (run for real, 2026-12-07)

gwf 3.0.0 from a pixi environment inside the walled folder and from one
outside it (mounted read-only), and gwf 2.1.1: `gwf run`, `gwf status` from
submitted to completed, a target that depends on another, `gwf cancel`, `gwf
logs` with content (stdout and stderr), and a workflow of 6 targets under a
limit of 4 live jobs (gwf stops at the fifth with walls' message; a second
`gwf run` submits the rest). gwf 1.7.2 was run on 2026-12-10, see the record
of the Slurm limits below.

### Slurm access from a front end

A front end needs `--no-private-pid` (no new `/proc` there), so the box can
see all host processes and signal the user's own, the walls process that
runs the broker among them. Tried from such a box against the walls process:
its environment, memory, memory map, working folder, root folder and open
files could not be read (only the numbers of its file descriptors can be
listed). Signalling it was not tried: killing it ends Slurm access for that
box, and stopping it while it holds the ledger lock delays other boxes'
submissions until the lock wait runs out (7 minutes), after which they are
refused with the holder named.

### Slurm access: what cannot be run for real here

An `sbatch` that the controller itself answers too late was run only with a
stand-in `sbatch` that answers late (see the record of the Slurm limits
below). For a controller-side submit filter that changes a job, the
read-back was only run by hand against a job submitted with larger values.
All cases of this item are covered by unit tests with a stand-in for Slurm.

### Ending a box when walls is told to stop (since 2026-12-07)

walls no longer replaces itself with Apptainer: it stays the parent of every
box, and on TERM or a hang-up it signals every process in the box and kills
what is left after five seconds. Before, a box with an interactive shell ran
on after `kill <walls>` (bash ignores TERM, and Apptainer does not pass a
hang-up on). Run for real, without and with Slurm access: TERM and HUP to
walls with the shell idle and with a command running, and the terminal
closing, both with a login shell as session leader and with walls as session
leader (each time the box was gone within half a second and nothing was
left); on a compute node with a private process namespace, an ordinary
command (TERM), a command deaf to TERM and HUP (killed after the five
seconds), and a box with Slurm access (HUP, run folder removed); Ctrl-C,
exit codes and piped input of an ordinary box. `srun --pty walls` with the
terminal closed: Slurm ended the job within 2 seconds. Expected and not
tried: a daemonised process in a `--no-private-pid` box survives (it no
longer leads back to the box); with walls itself killed with KILL the box is
orphaned, as before. The earlier note that a box survives a closed terminal
came from a test that made walls the session leader with nothing above it;
in a normal terminal the box ended also before this change.

### Slurm access: what is left out

Relayed `srun`, GPUs, `scontrol` beyond `show job`, and one-line `scontrol`
output. A box, and so a job's box, runs on UTC (no time zone is set in any
box). A job waiting in `sbatch --wait` is looked at every 5 to 30 seconds,
one `squeue` call each time. On 2026-12-11 these were decided as limits
(plan D8) and are stated in `_README.md`, except the time zone, which will
be passed into boxes (plan C21).

### Slurm access: findings of the third review that are not fixed (2026-12-07)

Details were in section 8 of the Slurm plan (removed 2026-12-14, in the history). The fixes made after that review
are covered by unit tests only, except the reordered start of a job's shell
and the refusal of arguments with line breaks, which were also run for real.

### Files a box has written, used on the host

A `PATH` folder inside the walled folder is one case of a general point,
described in the README under "Files a box has written": git hooks, a
`Makefile`, `.envrc`, pixi tasks and editor settings are others. A box can
put programs into a folder it can write to. When that folder is on the host
`PATH` (a pixi or conda environment in the project, activated in the shell),
the host shell runs them outside any box the next time their name is typed:
`walls` itself, `git`, anything. walls cannot prevent this; it happens
before walls runs. What walls does (2026-12-07): it never runs an
`apptainer` or `singularity` that lies in the walled folder, a read-write
mount, the box home or the scratch folders, and passes over such a one on
`PATH` (run for real: walls 0.3.1 ran a planted `apptainer` on the host, the
fixed walls did not). The item also listed as not done "the same care for
the Python that runs walls outside Slurm access"; that was built on
2026-12-10 as plan C5 (see "walls installed where a box can write" above and
below).

### Slurm client without `MIME::Base64` (2026-12-08)

The plain `docker://ubuntu` images (27.04; 24.04 and 26.04 were refused the
same way) have only `perl-base`, without `MIME::Base64`, and the perl of
27.04 refuses `pack("m")`. The client now does base64 with `pack("u")`. Run
for real on the front end in a box on the 27.04 image (`--no-private-pid`):
`squeue`, `sinfo`, `sacct`, `sbatch --test-only`, and `sbatch` with `--wrap`
and with a script on stdin were accepted. The files of the 24.04 and 26.04
images are gone.

### Slurm limits a box can read (`LIMITS-PLAN.md`): what has been run for real (removed)

2026-12-10, Slurm 25.11.6, home folder on NFS 4.2 with `local_lock=none`,
walls from the source tree with a `WALLS_HOME` of its own, account
`xy-drive`.

*In a box on a front end (`--no-private-pid`):* `walls-limits` (all 22 keys,
`--help`, another argument refused with 77, read by a `sh` loop, counts
moving with submissions, cancelled jobs and the daily count); every kind of
`sbatch` refusal with its stderr line and exit code: `never` (77) for an
option that is not allowed, a time limit and an array over the limit, a
dependency that is not allowed, a script that cannot be opened, `--help`, a
`--dependency` value over 4 KiB and a 200 KB `--array` in a `#SBATCH` line
(no job folder left behind); `later` (75) at the live-job limit, naming the
folder's and the user's cap; `tomorrow` (76) at the daily limit; Slurm's own
refusal (`--constraint=nosuchfeature`) passed through with exit 1 and no
walls line; `--test-only` accepted, and refused with 75, 76 and 77 as the
submission would be; `sbatch --wait` returning a job's own exit code 76.

*In a box on a compute node* (`srun`, private process namespace):
`walls-limits`, a job with `--wait`, a refusal; the box's clock is UTC and
`day_ends` agreed with it.

*The claim file:* a 16-task array on four nodes (all tasks ran, one claim
`started <array job id>`, no temporary file left); `link()` raced between
the front end and two compute nodes on 1500 folders in five runs
(`race.py`, since 2026-12-23 in `test/cluster` with `race.sh`: each folder had exactly one winner and
its text, with all three winning some); a pending job whose folder was given
`abandoned` by hand started when its dependency ended, printed the one line,
exited 1 (`FAILED 1:0`) and wrote nothing, and a job waiting for it with
`afterok` was cancelled by Slurm; another such job was left out of
`walls-limits` and cancelled by the next submission.

*The lock across hosts:* held on a compute node, the front end was refused
after its wait with the holder's host and process number, and got the lock
when it was released.

*`sbatch` timeouts*, produced with a stand-in `sbatch` in `slurm.bin_dir`
that submits with the real one and answers 150 s later: with the job started
meanwhile, `sbatch` returned 0 and the job id from the claim after the
two-minute wait, while a second box's `walls-limits` and `--test-only`
answered at once and its `sbatch` waited for the lock and went through; with
the job still pending, the answer was `later`, the job was cancelled,
nothing was counted and its folder was pruned at the next box start.

*The duplicate guard:* an `sbatch` client killed before the (late) answer,
then the same request again: `unknown` (74) naming the job that had been
accepted.

*gwf through the broker:* gwf 3.0.0 makes one `sbatch` attempt for a target
that is refused and shows walls' line as its error (its source has no
retry); gwf 1.7.2 (Python 3.7, first run of a 1.x) runs, tracks and cancels
targets, and repeats a refused `sbatch` three times, 0, 1 and 2 s apart.

*On the host:* `walls config show --global` and `walls doctor` with the user
caps and where `auto` comes from, `walls slurm jobs`, `walls slurm prune`.

### Slurm limits: covered by unit tests with a stand-in for Slurm only, or not at all

The lock wait running out was run for real only with a short wait. The real
runs used one walled folder. No submit filter here changes a job. Older
brokers (walls 0.3.4) write the local date into `submissions.json` and drop
the per-folder counts. When the job id cannot be written at all, a second
plain write is tried; after that the job is found again only through its
`started` claim. An older installed walls ignores the claim. A job that was
given up is cancelled by job id when a submission sees it, so one that Slurm
takes after the broker looked stays pending until then, or until it starts
and exits with 1. `walls-limits` shows the box the user's live and daily
totals over all folders, which `squeue` did only in part. In the test suite,
one full run hung once (stopped after 280 s, not reproduced in eight further
runs, test not identified).

### Python 3.9/3.10

Tests ran on Python 3.13 only. The source parses as Python 3.9 syntax.

### Interactive session in a box with its own process namespace

This is now the default (`apptainer.private_pid`, `--pid --ipc`). On a
cluster compute node a box started this way saw 4 processes instead of
about 5300. On the front end no box is started, because files are mounted over
`/proc/cpuinfo` and `/proc/stat` there and the kernel then refuses a new
`/proc` mount.

### No equally safe box on the cluster front end (removed)

The alternatives were tried there and rejected: `--pid --ipc --no-mount
proc` hides the host's processes, but Claude Code does not start without
`/proc` ("Can't access working directory /work"), and `/dev/stdout`, bash
`<(...)`, `ps` and `free` break. Binding the host's `/proc` into a private
process namespace stops signalling but still shows all host processes, and
process numbers no longer match (`ps -p $$` and `pkill` fail). The overmount
is in every session of the user, including `systemd --user`, so there is no
clean mount namespace to start from. This is stated as a limit in
`_README.md` under "Processes" (plan E4).

### Abstract unix sockets on a compute node

64 abstract sockets with short random names were listening on a compute node
(2026-12-07) and are reachable from a box through the shared network
namespace. Their owners could not be seen without root. Slurm and munge use
path sockets, which a box does not have.

### The network namespace is shared

A box has the user's full network reach on the host, including services on
the host's `localhost` (788 listeners on the cluster front end, mostly other
users') and abstract unix sockets. Documented in the README, not fixed. What
was found on the cluster:

- `--net --network none` starts unprivileged and leaves the box with only
  its own loopback, so Claude Code cannot reach its API.
- Any other `--network` type needs root, and `slirp4netns`/`pasta` are not
  installed on the host.
- A possible fix: start the box with `--network none`, keep walls running as
  the parent of Apptainer, and let it relay a unix socket in the box's
  scratch folder to the cluster proxy (`HTTPS_PROXY`, a separate machine).
  In the box a forwarder (`socat` is in both the `universal-linux` and the
  `ubuntu` image) connects a local port to the socket. Only programs that
  honour `HTTPS_PROXY` would get network; `ssh` and `git` over ssh would
  not. Not built: walls would have to pass signals, the terminal and the
  exit code through instead of replacing itself with Apptainer. (Since
  2026-12-07 walls does stay the parent of every box.)

### Proxy variables on compute nodes

The cluster profile says internet connections must go through the proxy.
Corrected 2026-12-10: a box does get the proxy variables of the shell walls
was started in, because Apptainer passes them through `--cleanenv` (checked
with `apptainer exec --userns --contain --cleanenv ... env`: `http_proxy`,
`https_proxy`, `HTTPS_PROXY` arrive), a password in them included; a job's
box gets none (plan D7, C18). The front end reaches the internet directly,
so Claude Code works in a box there. Whether compute nodes do is unchecked;
the check is `srun --pty curl -sS --noproxy '*' -m 6 -o /dev/null -w
'%{http_code}\n' https://api.anthropic.com`. The item said: if not, the
variables must be added to `shell.env_pass`, perhaps by default.

### A box can plant code in the walled folder that later runs on the host

For example `.git/hooks`, `.git/config` (`core.fsmonitor`, `core.pager`,
aliases), a `Makefile` or scripts. Documented in the README, not prevented.
For git, `walls push` (2026-12-08) is the answer: the host never runs git in
the walled repository. Mounting `.git/config` and `.git/hooks` read-only in
the box was tried and dropped: it refuses every direct write from the box,
but the kernel drops the box's mount as soon as the host replaces the file
or folder by rename (`git config` on the host, an editor saving), and the
box can write from then on. walls could put the mount back from outside
(joining the box's user and mount namespaces worked, on the front end and on
a compute node), but that needs a watcher and still leaves a gap, and with
the file read-only `git checkout -b x --track y` in a box exits 0 without
recording the upstream.

### `walls push`, not yet tried

The tests push to a local bare repository with real git (2.52). In a
repository with Git LFS the LFS objects are not copied into the push clone,
so the push will probably fail. Git older than 2.29 lacks
`--no-write-fetch-head`. In a walled folder that is a linked worktree,
`.git` is a file that names another repository. Not built, and decided as
limits on 2026-12-11 (plan D8, stated in `_README.md`): mounting the push
clone read-only in the box so that the box can fetch other people's commits
without credentials; a warning when git is run on the host in a walled
repository (walls is not running then). A `walls push` is refused when the
remote branch has moved, so two people pushing to the same branch need a
merge in the box in between.

### `--userns` on a setuid Apptainer install

walls passes `--userns` at every start. The escape it guards against
(reading `/proc/<pid>/root` of a host process from a box started in setuid
mode) was reasoned from the kernel's access check, not reproduced: the
cluster has no setuid Apptainer. The item is now under "Cannot be checked
here" in `OPEN-ITEMS.md`.

### The box's own terminal (plan C2, built 2026-12-10)

A box used to hold the terminal walls was started from and could put
characters into its input; it now gets a pseudo-terminal of its own (the
runs are above under "the box's own terminal (plan C2)": the code before the
fix failed every case on the front end and on a compute node, the fix holds
in all). The runs used a pseudo-terminal held by a script. In a box with
Slurm access the broker's threads are running when the box is started; the
child is made by a helper program for that reason.

### Mount rules (plan C3, built 2026-12-10)

A `PATH` entry, a mount asked for, the walled folder and the image used to
be resolved through links a box could have made, and names with `,` reached
Apptainer's `--bind`; the rules are now in `_README.md` under "What is
mounted" and the runs above under "mount rules (plan C3)" (the code before
the fix let a box read and write a folder outside it). The job's second look
at its mounts when it starts is covered by unit tests only (a mount changed
between `sbatch` and the job's start). The image as a link to a folder is
refused before Apptainer sees it, so what Apptainer would have done was not
run. The runs were on the front end.

### Host programs and their environment (plan C4, built 2026-12-10)

walls used to start `bash -ic`, `git`, `unshare`, an editor and Apptainer by
name through the whole `PATH` and with the whole environment; it now looks
programs up outside every place a box can write and builds each environment
from a list (`src/walls/hostenv.py`, README "Programs walls runs on the
host"; the runs are above under "host programs and their environment (plan
C4)": before the fix a planted `bash`, `unshare` and editor ran and
`APPTAINER_BIND` mounted a folder into the box). `walls push` with a planted
`git` or `ssh` and with `GIT_SSH_COMMAND` set is covered by unit tests only.
A job's box with `APPTAINER_BIND` set on the compute node is covered by a
unit test of the environment only.

### `walls image build` and definition files (plan C6, built 2026-12-10)

A definition file in a place a box can write is refused; with
`--allow-box-file` walls shows it and asks, and still refuses `%setup`,
`%pre`, `%files`, `%appfiles`, a bootstrap other than `docker`, `oras` or
`library`, a local `From:` and template variables in the header. For your
own definition file, host sources in a place a box can write need
`--allow-box-sources`. The build is made from a copy of the file in
`~/.walls/build`. How Apptainer itself reads a definition was taken from its
documentation. Run for real once: an own definition (`Bootstrap:
localimage`, `%post`) passed the checks, `%post` ran, and the build was
stopped by my nine-minute limit while Apptainer wrote the 3 GB image, so no
finished image was seen; a first try failed with "Disk quota exceeded"
because Apptainer's temporary folder was in the home. Refusals of a file in
a walled folder were run for real (no build started).

### Smaller points of the same review

The reviewer recalls `git upload-pack` being safe on a repository a box
controls only from git 2.45.1 and its backports (to be checked; the host has
2.49 and newer). The checks for places a box can write knew only the launch
at hand, not other walled folders: since 2026-12-10 walls keeps a record of
them (`walls config walled`, plan C1), which the checks of plan C2 to C6
use. The record is covered by unit tests; against the real `~/.walls` only
read: seeding would find `/home/kmt/phasic`, and the scratch folders
identify `/home/kmt/walls` and `/faststorage/project/baboons_v3_calling` for
paths inside them. The record has one file per entry, made exclusively.

### `walls push` can show fewer files than it pushes (found in review, 2026-12-10; plan A8)

For a branch that is new on the remote and shares no commit with it, the
file summary and the warning for files that act by themselves come from a
difference against the parent of one commit, picked by commit date, which a
box sets. The reviewer built such a history against a local bare repository:
a `.github/workflows` file in the pushed tree, a summary of 2 files, no
warning. The number of commits shown was right, and the push still waits for
"y".

### Jobs can be requeued uncounted (same review; plan A10)

Submissions do not carry `--no-requeue`; the cluster requeues after a node
failure, and the job then runs its time limit again. A box cannot cause it.

### walls installed where a box can write (plan C5, built 2026-12-10)

walls now refuses to start a box when its Python, its package, its command
or any module path entry lies in a place a box can write, or a read-write
mount lies inside its installation; `install.allow_writable` switches that
off (`src/walls/selfcheck.py`; the runs are above under "walls installed
where a box can write (plan C5)"). Only a planted third-party module such as
`click` is stopped; the README says what cannot be closed. The runs used the
source tree with `python -P`; the walls on my `PATH` is the released one.
`-P` does not exist on Python 3.9 and 3.10.

### Two ledgers of one user (same review; plan C9)

A broker takes a live job with the comment `walls:N` for its own when its
folder `jobs/N` has an `abandoned` claim, and cancels it. Numbers start at 1
in every `WALLS_HOME`. Seen in the code, not happened: in the real runs of
2026-12-10 the test brokers cancelled only jobs of the test ledger (checked
against `sacct`).

### `scancel` is not limited to the box's own folder

A box can cancel any job that a box of the same user submitted, from
whatever walled folder. `box_folder` is recorded for each job since the
limits work. Folder limits are no security boundary either way: all boxes of
a user share one box home.

### Placeholder author (removed)

`pyproject.toml` had `Your Name <your@email.com>` as the author. It names
the author since 2026-12-11 (plan D13, E6).

### conda dependency on `tomli`

`conda-build/meta.yaml` drops the `python_version<'3.11'` marker from
pyproject dependencies, so the conda package always requires `tomli`. That
is harmless but unnecessary on Python 3.11 and later.

### Module name (removed)

The setup and doctor logic is in `src/walls/provision.py` (the plan said
`setup.py`); renamed to avoid confusion with packaging files. Nothing is
open (plan E5).

### Conda channel

`walls` is on PyPI (0.3.4, seen 2026-12-10).

## What a box is told about itself (2026-12-12)

`test/cluster/info.py` on a compute node, test image and a `WALLS_HOME` of
its own, Claude Code 2.1.346 from the test installation (no login).
Holds, 10 of 10:

- In a box `/walls/info/info.txt` is there, `walls-info` prints the same,
  it is the first `walls-info` on `PATH`, and `WALLS_BOX` is 1.
- `/etc/claude-code` holds `CLAUDE.md` with the constant text and nothing
  else. Appending to either file, adding `managed-settings.json`, moving
  the folder and removing the file all fail.
- `walls --dry-run` on the host prints the same text.
- A second box of the same folder, started with `--rw` while the first
  ran: each read its own text.
- With `claude.instructions = false`: no `/etc/claude-code`, `/walls/info`
  as before.
- The same two mounts in a second image (27.04).
- Claude Code started through walls opened and read
  `/etc/claude-code/CLAUDE.md` (watched from the host with inotify), then
  stopped at "Not logged in". That it acts on the text is not shown by
  this.
- Under the relay with Slurm access the text named the list entry and the
  Slurm commands. The box of the job it submitted had a text of its own
  ("started for a Slurm job", no network, cannot submit, the list entry
  not in it), the same instructions, `WALLS_BOX=1`, and could not write
  them.
- `WALLS_HOME/info` held six folders named by their content and nothing
  half-made.

After a review of the code (same day) and its fixes, the same run again:
holds, 10 of 10, now also with the walled folder at its own path ("the
folders above the walled folder are empty" in the text) and exactly six
folders in `WALLS_HOME/info`.

Claude Code with a login, by the owner with the installed 0.4.5 (same
day), prompt "fetch https://github.com" in a box. With the host's network:
it read the info file, said that the network is not limited in this box,
and fetched the page. With `apptainer.network = relay` and
`api.anthropic.com:443` as the only list entry, in a new box: it named
the limit and stopped. Not tried: a small task inside the folder (it
should read nothing), and a question about what the box allows.

Before the design, same day: a box can write under `/etc`, `/opt` and `/`
(lost when the box ends); `/tmp` outlives the box and is shared by the
boxes of one folder; a write beside the walled folder answers "Read-only
file system"; the host's `walls` is on the box `PATH`.

## Presets and a setup with a limited network (2026-12-12)

Which hosts the tools ask for (`test/cluster/presets.py`, compute node,
test `WALLS_HOME`, through the site's proxy): each tool was run under the
relay with an empty list, what the relay refused was added, and the tool
run again until it worked.

- `pixi add` from conda-forge and from bioconda: `conda.anaconda.org`.
  `pixi add --pypi` also asked for `conda-mapping.prefix.dev` and
  `pypi.org`.
- `conda create` (the host's conda, with its `defaults` channel):
  `repo.anaconda.com`, `repo.anaconda.cloud`; it also asked for
  `public.telemetry.anaconda.com` and worked without it.
- GitHub: clone and `ls-remote` `github.com`; a raw file
  `raw.githubusercontent.com`; a release download
  `release-assets.githubusercontent.com`; a source archive
  `codeload.github.com`; the API `api.github.com` (which then answered 403
  by itself, the rate limit of a shared address).
- The Claude Code installer: `claude.ai` and `downloads.claude.ai`; it
  also asked for `registry.npmjs.org` and `api.anthropic.com` and worked
  without them. `claude update` and `claude -p` (no login) needed nothing
  more. `platform.claude.com` is in the preset from Anthropic's list of
  required hosts; a login under the relay was not tried.
- `pip` and `uv`: asked for `pypi.org`, and failed with it allowed.
  `pypi.org` did not answer from this cluster that day, from a compute
  node through the proxy and from the front end directly, outside walls
  too. So the `python` preset (the two hosts PyPI serves from) was not
  tried to the end. No R in the test box.

A first form of this run said the installer "works" with nothing allowed:
`curl ... | bash` ends well when the download is refused. walls' own
install script had the same flaw (fixed, 0.4.7).

The whole way (`test/cluster/setupnet.py`, same day): holds, 12 of 12.
Before setup a start says that the network was never chosen.
`walls setup --network packages --yes` set the relay with the presets
`claude`, `python` and `conda` and installed Claude Code in a box under
it, without a question. `walls net list` and `walls doctor` showed it. In
a box Claude Code ran and the info file named the preset that was not on
the list. `walls claude update` ran under the relay. `pixi add` worked.
`git clone` from GitHub was refused; `walls net log --summary` named
`github.com` as part of the preset `github`, and
`registry.npmjs.org` as asked for by the installer and not needed, and
proposed the preset only. `walls net allow github` asked, added nothing
on Enter, refused `127.0.0.1:8888`, and added the preset on a yes; the
next box cloned; after `walls net remove github` the next box was
refused again.

After the code review of release A (same day): the fixes (a single
GitHub host is asked for; a setup left at the question stays a new one;
on a host without a private process list a new setup stops before it asks
or writes; entries typed in another form count as the same entry; the
summary lists only "not on the list" refusals) have unit tests, 854 pass
on Python 3.13, 3.9 and 3.10 (one skipped on the older two), and
`test/cluster/setupnet.py` holds again, 12 of 12, in a fresh folder.
Not run for real: `walls setup` on a front end (stand-in for the probe).

A usability review of release A (same day) read only what a user sees:
a transcript of walls' output, the guide and the changelog. Its findings
were about words and order and are applied: setup ends with the command
that starts Claude; the restart after `walls net allow` is spelled out
(quit, close the box, same command with `--continue`); the summary says
what to do about a host walls does not know and that R packages come
with conda; a misspelled preset is helped and given no command to copy;
on a front end setup says the command first and creates nothing; the
setup question says what option 2 still does not open; Claude's
instructions say to try what is allowed before asking. Not done, would
need building: presets for R and Hugging Face, `walls net` refusing to
run in a box, a setup that sends itself through `srun`. Not done, a
choice of words for the owner: "site" for an internet host, one name
for the list and for the limit throughout.

The owner's run (2026-12-12, the repository's code, a `WALLS_HOME` of its
own, compute node): `walls setup` asked the network question, choice 2,
GitHub no; Claude Code installed through the relay; `walls -- claude`
started and the first login to Claude worked with the `claude` preset as
it is. The same run, first made by mistake with the released 0.4.6 from
the home folder, showed the refusal "the Python that runs walls is in
/home/..., a folder a box can write to" (fixed: the folder a command is
typed in no longer counts when the box gets another).

## The settings table and `walls menu` (2026-12-12)

Unit tests: every setting has an entry in the table and a screen in the
menu; each screen with typed answers; a weakening change is written only
after the word `yes` (not after Enter, `y` or `no`); the scope question
in a walled folder; refusals are the command's own; what was refused
offers presets only; values with escape sequences; the menu in a box.
875 pass on Python 3.13, 874 and one skipped on 3.9 and 3.10.

On a pseudo-terminal (a settings folder of its own, no box started): the
menu ran with typed answers, limited the network and lifted the limit
again. A `yes` sent together with the number, before the question was
shown, was discarded; the `yes` typed at the question was taken.

Not tried: the menu by someone new to walls; the menu through
`srun --pty`; its Claude Code screen installing for real.

After a review of the menu (2026-12-13): fixed and unit-tested: a change
is held against the value where it is written (a folder's own higher
value hid that a change for all folders weakens); every addition to the
list of hosts takes the word `yes` (`y` at the command's own question
was enough, and presets other than `github` took none); the numbers of
the network screen do not move; the command, the resolved folder and the
scope are shown before the question; a folder that does not exist and a
badly formed entry are refused before any question; entries are removed
where they are written, built-in ones are marked; a folder's list of
partitions is written whole; "back to what is built in"; values that
start with a dash. 877 pass on Python 3.13, 876 and one skipped on 3.9
and 3.10; the pseudo-terminal walk again.


## `walls menu` with arrow keys (2026-12-13)

Unit tests (887 pass on Python 3.13; 886 and one skipped on 3.9 and
3.10): the key decoder (arrows in both forms terminals send, Enter, space,
the end of input; twelve kinds of other input dropped whole; an arrow in
pieces inside and outside the wait); the menu on a pseudo-terminal of the
test's own: moving, ticking, the right arrow into the list of hosts and
the left arrow back, a screen drawn in place of the one before, the word
`yes` typed in the terminal's ordinary mode, keys sent all at once, a
list longer than the terminal shown in part, Ctrl-C, TERM and the end of
input with the terminal put back, numbered questions with `--numbers`,
`TERM=dumb` and a terminal of 8 lines, no colour with `NO_COLOR`. Every
screen again with numbered answers, among them: hosts a box asked for as
rows without a tick (only names on port 443, no address, no name of the
local network, nothing that was refused for another reason, at most 15),
written only after `yes`; rows that do something are apart and say what
they do.

Through `srun --pty` on a compute node (`test/cluster/menukeys.py`, a
settings folder of its own, no box started, one short job per case): the
real menu limited the network, opened the list, ticked `python` with the
word `yes`, was asked for `conda` and left it. This held with the keys
sent one at a time, all in one write, every byte on its own 5 ms and
60 ms apart, with answers of a terminal and function keys between the
keys, and with the window resized on the way. Ctrl-C ended it. The
terminal was in its ordinary mode after every case. With every byte
200 ms apart (longer than the 0.15 s the rest of an arrow is waited
for) the arrows were lost and nothing was changed. The same cases ran
without srun, with the same results.

The menu on a screen of its own (the terminal's alternate screen, later
the same day): unit tests on the pseudo-terminal (a screen holds only
its menu; a command's output is on the ordinary screen and read until
Enter, other keys do not go on; the question where a change counts is
asked below what was typed; after the menu, Ctrl-C and TERM the ordinary
screen is back and shows the commands that were run). The cases above
ran again with it, without srun and through `srun --pty`.

Not tried: a real terminal program over ssh with a person at it, inside
`tmux`, a terminal that is not UTF-8 (the arrows are then written as
words), a box printing to the same terminal while the menu is open, and
the job step cancelled while the menu waits.

The question before a host is allowed (2026-12-14): yes or no by arrow
keys on the menu's own screen, in place of the typed `yes`. Unit tests:
the text per preset and the general one, the rows, the cursor on No, keys
sent ahead of the question dropped. `test/cluster/menukeys.py` again,
locally and through `srun --pty` on a compute node: all eight cases hold
(`python` allowed with Up and Enter, `conda` asked and answered No, the
question alone on its screen; with arrows lost, nothing allowed). Seen by
hand in a terminal of 16 lines: the text is cut, the question whole. Not
tried: at a real terminal, by a person.

`walls permissions` for the current folder only, and the network per
folder (2026-12-14). Unit tests: every change of the menu is written for
the folder and none with `--global`; no question where a change counts;
what is set for all folders is shown and its row names the command; the
folder is put on the record of walled folders and the home folder is
refused; `walls net allow` and `remove` for the folder, with `--global`,
and what stays; a folder's kind of network and hosts beside those for all
folders; every question before a weakening change as yes or no on the
menu's screen. `test/cluster/menukeys.py`, locally and through
`srun --pty` on a compute node: all eight cases hold. Not run for real: a
box started with a folder's own list or kind of network.

`walls permissions` after two adversarial reviews (2026-12-14): the
settings of permissions only, no row that names a command, and the
navigation made the same on every screen. Unit tests: what the menu holds
and that nothing in it is a command; rows set for all folders and built in
cannot be chosen; the Variables screen; on a pseudo-terminal: the left
arrow does not quit, the cursor stays on its row when a list grows,
choosing what holds does nothing, the hint follows the row.
`test/cluster/menukeys.py`, locally and through `srun --pty` on a compute
node: all eight cases hold.

The network of one folder, for real (2026-12-14, `test/cluster/foldernet.py`
on a compute node, Slurm 25.11). For all folders: the relay with one host.
A box in a folder with one more host of its own was let through to both
and refused a third (the relay's log names that one for the folder); a box
in a folder without hosts of its own was refused the first folder's host;
a folder with `apptainer.network = none` of its own had no network while
the first folder was as before; a folder with `host` of its own had the
machine's network and nothing in the relay's log. A job from the box with
a list had no network, a job from the box with the machine's network had
it. `walls net list` showed each folder its own. Seen on the way, and as
designed: the test's ledger counted the 14 live jobs of another ledger of
the same user against the limit for all boxes together.

`SLURM_ACCOUNT` in a box (2026-12-14). On a compute node, walls started the
way the alias of the guide does (`SLURM_ACCOUNT=xy-drive srun ... walls`):
the box read the variable, and had neither `SBATCH_ACCOUNT` nor the job id
of the step. Not run: a job submitted from such a box (that the variable
does not choose its account is a unit test only).

The tests of the menu on a pseudo-terminal under load (2026-12-14): 16 runs
of `test/test_menu_keys.py` at once on 16 cores, three rounds. Before, about
one run in 16 failed, in two tests; both were the test helper (a spare `q`
typed into the terminal the menu had given back, and a screen read a set
time after `q`). After the change, 48 runs passed. The whole suite, six
runs at once on Python 3.10: one run in six failed in
`test_walls_as_parent_signals` (`test/test_slurm.py`), which sent its signal
a set 0.4 s after the start, before walls had its handlers, and used a
Python as the box, which ends with 1 when interrupted while starting. It
now waits for the handlers and uses `sleep`: 48 runs of it at once passed,
and eight runs of the whole suite at once (3.10 and 3.9) passed.

`walls permissions` in three more terminals (2026-12-14,
`test/cluster/menukeys.py`, local and through `srun --pty`, 11 cases, all
hold). With a locale that is not UTF-8 (`da_DK.iso885915`) the walk does the
same and every byte written is ASCII (`->` for the arrow). In a pane of
`tmux` (a server of the test's own, no configuration read; with srun inside
the pane) the walk does the same, the menu has the pane to itself and the
commands are in sight afterwards. With the job cancelled by `scancel` while
the question about the hosts of python was open, srun ended, the terminal
was put back, nothing was added to the list and the settings were read as
before. No test job was left.

A box home for each folder, for real (2026-12-14, `test/cluster/ownhome.py
DIR install` on a compute node, Slurm 25.11; twice, the second time with the
code as committed). Three folders: two with a home of their own, one with
the shared home. The first box in a folder made its home under
`wallshome/homes`. A file, a line in `.bashrc` and a program in
`~/.local/bin` left by a box of one folder were there for a later box of
that folder and for a job it submitted, and not for a box of the other
folder or of the folder with the shared home; what the shared-home folder
left did not reach the others. `walls --dry-run` told each box whose home
it has, and the record of walled folders held both homes. Claude Code was
installed into one folder's home with the network limited to the preset
`claude` for that folder (204 MB on disk), ran there (`claude --version`),
was not there in the other folder (exit 127), and `walls doctor` in the
other folder said it is missing. The box that installed had a work folder
named after that home. No test job was left.

## 2026-12-18: the presets `literature` and `sequences` from a box under the relay

`srun -A xy-drive -t 30 python test/cluster/sciencehosts.py DIR`, one test
job on a compute node, a `WALLS_HOME` of its own, the site's proxy as a
shell uses it. Only public pages and queries were asked for. 50 checks,
all held:

- `walls net allow literature` and `walls net allow sequences` wrote the
  hosts into the folder's list.
- From a box under the relay, `curl` reached each of the 43 hosts of the
  two presets: the relay passed the connection and the server replied.
  41 replied 200 or a redirect. `api.semanticscholar.org` replied 429
  (it asks callers without a key to slow down) and the front page of
  `europepmc.org` replied 403 to curl; both were reached.
- Hosts in no preset were refused by the relay and appeared in
  `walls net log --summary`: `1000genomes.s3.amazonaws.com`,
  `storage.googleapis.com`, `zenodo.org`, `figshare.com`.
- No host of the presets was in the log of refusals.

Not run: a real tool against these services (Entrez Direct, Biopython,
the Ensembl VEP, an SRA download), which may ask for further hosts or
follow a redirect to one; a large download to its end; a search by Claude
itself.

## 2026-12-18: the preset `pathways` from a box under the relay

The same script and kind of run as above (`test/cluster/sciencehosts.py`,
one test job), now with the three presets. 57 checks, all held: the 43
hosts as before, and for `pathways`

- `string-db.org` (its version query), `stringdb-downloads.org`,
  `db.indra.bio` (a statement query, answered without a key),
  `discovery.indra.bio` and `network.indra.bio` each replied 200 through
  the relay;
- `api.indra.bio`, which is in no preset, was refused by the relay.

Not run: a STRING enrichment or network query, an INDRA path search, and
whether INDRA gives evidence sentences without a key.

## 2026-12-18: the preset `pathways` with Reactome, GTEx, ENCODE, HPA, ChEMBL, PubChem, Open Targets

The same script and kind of run (`test/cluster/sciencehosts.py`, one test
job). 68 checks, all held: the 53 hosts of the three presets each replied
through the relay. New for `pathways`, each with a query of public data
that replied 200: `reactome.org` (its version), `gtexportal.org` (its
tissue list), `www.encodeproject.org` (a search), `www.proteinatlas.org`
(one gene's record), `pubchem.ncbi.nlm.nih.gov` (one compound's formula),
`api.platform.opentargets.org` (its schema), and the pages of
`www.gtexportal.org` and `platform.opentargets.org`. `rest.kegg.jp`,
which is in no preset, was refused by the relay.

Not run: a download of an ENCODE or GTEx data file (expected to be
refused, as their files are on cloud storage; not looked at), a ChEMBL or
Expression Atlas query from a box (their host, `www.ebi.ac.uk`, was
reached), an Open Targets query (a POST request) from a box.

`walls permissions` with its new layout and colours (2026-12-19, branch
`menu-tidy`, `test/cluster/menukeys.py`): 10 cases locally and 11 through
`srun --pty` on a compute node, all hold. The cases are those of 2026-12-14:
keys whole, at once, in pieces and with noise, a resize, Ctrl-C, a locale
that is not UTF-8 (every byte written is ASCII), a pane of `tmux`, and the
job cancelled while a question was open. What a change says is on the menu's
own screen, and the commands are in sight on the ordinary screen once the
menu has ended. No terminal of the run said what its background is, so the
colours were those for an unknown background.

## 2026-12-29: the cluster scripts changed for 0.6.0

On a compute node through `srun` (`sharedpid.py ... frontend` on the front
end), each in a fresh folder with a copy of `ubuntu.sif`, walls from the
source tree at 0.6.0.

- `ownhome.py DIR install`: holds, 9 of 9. What a box leaves in its home is
  there for later boxes and a job of the folder, and not for the other
  folder; Claude Code installed under the preset `claude` alone.
- `sharedpid.py`: holds on the front end (3) and on the node (2).
- `setupnet.py`: 12 of 13. The one that failed looked for a text of an earlier
  version (hosts are added for the folder, not for all folders); script
  corrected. `pip download` did not work, as on 2026-12-12.
- `images.py`: the pull of the default image from Microsoft's registry broke
  off (`stream error ... CANCEL`), so the parts that need that image (`setup`,
  most of `shell`, `job`) say nothing. The parts `old` and `keyring` hold, and
  an interactive shell in the image copied by `setup.sh`.

The broken pull showed two wrong messages, fixed after the run: a box under
the relay without an image was refused because "the image has no perl", and
`walls doctor` failed a box home that is not made yet.

Again the same day with the fixes, in fresh folders: `setupnet.py` holds, 13
of 13, and `images.py DIR setup shell job` holds, 8 of 8. `walls setup` from
nothing pulled the default image (297 MiB, 140 s), `walls claude install` then
worked in a folder, and `walls doctor` had no failure. Claude Code 2.1.358 ran
in a box of that image, and a job from such a box ran to its end. `pip
download` still did not work; the reason was not looked for. The image called
"universal-linux" in the script's output was a copy of `ubuntu.sif`.

## 2026-12-29: most scripts of `test/cluster` in one go (`all.sh`)

By the user, on the front end and in five Slurm jobs (cn-1047 and others),
walls from the source tree after 0.6.2, `ubuntu.sif`. The first run since
`walls run` became required and the shared box home went. 29 checks of 24
scripts; the scripts were corrected for both changes before it.

- Hold: `mounts.py`, `hostprograms.py` (both hosts), `selfinstall.py`,
  `nonetjob.py`, `foldernet.py`, `relay.py`, `info.py` (with Claude Code),
  `proxyjob.py`, `group.py`, `perfolder.py`, `untried.py` (with `srunpty`),
  `review3.py`, `twoledgers.py`, `limits.py`, `deadbroker.py`, `requeue.py`,
  and `menukeys.py` through `srun` (with `tmux` and the cancelled job).
- Without a verdict of their own, as expected: `ending.py` (compute node:
  nothing left after TERM, HUP, KILL, `tmux`, `screen`; front end, shared
  processes: the daemon alone is left, now also after KILL, where
  everything was left on 2026-12-11), `sharedhost.py` (compute node: none
  of the host's processes, files or shared memory, no cgroup writable),
  `usual.py`, and `upgrade.py`: a job submitted by 0.5.1 ran to its end
  after the code was replaced by this version's.
- Failed for the script's sake, corrected after the run: `terminal.py`, the
  case `walls claude update` (its box has no Python; the four other cases
  hold on both hosts), and `pathparents.py`, which wanted `path.parents`
  refused for one folder (allowed since 2026-12-14; the rest holds).
- `sciencehosts.py`: every host was reached but `ftp.ebi.ac.uk`, for which
  the relay got no connection (502). The refused hosts were refused.
- `presets.py python conda`: conda works. PyPI does not: the relay let
  `pypi.org` through and no answer came in time. From a box the same day
  `pypi.org` failed three times of three and `files.pythonhosted.org` once of
  three, while `conda.anaconda.org` always answered. It is not walls: see
  below. `pip download` could not have
  worked in any case: the `python3` on that `PATH` has no `pip`.

Again the same day, corrected: `terminal.py` holds on the front end and on a
compute node (5 of 5 each), and `pathparents.py` holds. Outside walls
`pypi.org` gave no answer within 20 seconds, three times of three on the
front end and three of three on a compute node, and `ftp.ebi.ac.uk` answered
once of three: both are the site's network or the hosts, not the relay.

## 2026-12-29: logs and artifacts of Actions; `walls fetch`, `moved` and `prune` against GitHub

By Claude in a real box on a compute node (walls 0.6.2, GitHub with `list`).
All of these came through the relay:

- `gh run view --job ID --log` and `gh api .../actions/jobs/ID/logs` (244
  lines each), `gh run view RUN --log` (2146 lines), `--log-failed`, and
  `gh api .../actions/runs/ID/logs` (a sound zip file).
- `gh run download` of a 1.1 MB artifact (3 s) and a 28.7 MB one (5 s). The
  same two as zip files through `gh api`: both have GitHub's sha256.

In the same box, walls from the source tree with a `WALLS_HOME` of its own
and a clone of this repository set back five commits: `walls push --setup`
with the https address, `walls fetch --all` (2 branches, 91 commits, 3 MB)
and `walls fetch` (6 commits) with the printed git lines; `walls moved`
carried the push clone over; `walls prune DIR --yes` deleted that clone
(36 MB) and left the other folder's entry. No box home was involved, and
none of it ran on the host.

## 2026-12-30: `walls fetch`, `moved`, `prune` and the function `claude` by hand

By the user on the front end, in throwaway folders, with a list of commands;
the report was that all of it works, the output was not kept.

- `walls push --setup` with the ssh address of this repository, `walls fetch
  --all` and `walls fetch`, and the printed git lines run in a box.
- Claude Code installed and used in a folder, the folder renamed, `walls
  moved`, then `walls push` (shows the address) and `claude --continue`.
- The shell function `claude`: as a job, as a job with `-t` before `--`, and
  in an interactive job.
- `walls prune DIR` deleted what was kept for the folder after it was gone.

Found: `walls home list` was slow with large homes. It asked for the size of
every file, over NFS (one box home had 56,000 files). It shows sizes only
with `--size` now.
