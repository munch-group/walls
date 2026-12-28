---
title: How walls works
---

This page describes how walls confines a program, route by route. For each
way out of a box it says what walls does about it, where that stops, and
what is left to you. The last section is about the one route that is open
by default: the network.

For everyday use see the [overview](overview.qmd) and the
[command line](cli.qmd) pages.

## The goal and its limits

walls is made for shared file servers, where you can write to many files
that belong to many people, and so can any agent you start. A box lets a
program write to one folder and nothing else.

Three things follow from that goal and are true throughout this page:

- **The wall protects what is outside the folder.** It does not protect the
  folder from the program in it, and it does not protect you from files the
  program wrote once you run them outside a box.
- **Boxes of one folder share a home; boxes of different folders do not.**
  The boxes of each walled folder, and the jobs they submit, have a home
  folder of their own under `~/.walls/homes` (`paths.own_home`, on by
  default). What a box leaves there, a later box of the same folder
  meets, and no box of another folder does. Two things still join
  folders: a folder you mount read-write into both, and the one shared
  home, `~/.walls/home`, for folders where `paths.own_home` is off. An
  installation of an earlier version, where every box used the shared
  home, keeps it until you say otherwise (`walls setup` asks): Claude
  Code, its login and its conversations are there. The limits for all
  boxes together and the settings that are global only do not rest on
  the homes being apart.
- **walls fails closed.** Where a host cannot give a box one of the
  protections below, walls starts no box and says why. It does not fall
  back to a weaker box unless you set the named setting that allows it.

## What a box is

walls resolves its settings, writes a small start file for the shell, and
runs Apptainer as a child process:

```bash
apptainer exec --userns --contain --cleanenv --pid --ipc --no-mount bind-paths,hostfs \
  --home ~/.walls/home:/home/$USER --workdir ~/.walls/work/<box> --writable-tmpfs \
  --bind $PWD:$PWD:rw --pwd $PWD --bind <extra mounts> <image>.sif bash --rcfile /walls/bashrc -i
```

`walls run --dry-run` prints the exact command for the current folder.

| Option | What it does for the wall |
|---|---|
| `--userns` | The box runs in a user namespace. walls never uses Apptainer's setuid mode and fails if the host does not allow user namespaces. |
| `--contain`, `--no-mount bind-paths,hostfs` | Nothing of the host's file system is mounted unless walls names it. The site's configured bind paths are left out too. |
| `--cleanenv` | The environment of your shell does not reach the box. walls passes a short list by name. |
| `--pid`, `--ipc` | The box has its own process and IPC namespaces. |
| `--home`, `--workdir`, `--writable-tmpfs` | The box home is the folder's own, `~/.walls/homes/<box>` (or the shared `~/.walls/home`). `/tmp` and `/var/tmp` are private per folder. Writes outside any mount go to a throwaway layer. |
| `--bind $PWD:$PWD:rw` | The walled folder, the only place of yours a box can write by default. |

walls stays running beside the box for its whole life. It relays the
terminal, ends the box when it is told to stop, and, with Slurm access,
answers the box's Slurm commands.

All configuration is in `~/.walls/config.toml`, which is never mounted in a
box. Settings for one folder are stored there too, under
`[folders."<path>"]`, so nothing in a box can change what the next box
gets.

## Routes out of a box, and what covers each

### The file system

**What a box sees.** The walled folder read-write, the box home, its
private temporary folders, the image, and what you add: `--ro`, `--rw`,
`mounts.ro`, `mounts.rw`, and the folders on your host `PATH`, read-only.
Everything else is not there.

**Refusals that keep the boundary.** walls refuses to wall `/` or your
home folder, and refuses a read-write mount that contains walls' own
folders. `/run/munge`, Slurm's run folders and `~/.walls` are never
mounted, nor a folder in or around them.

**The parents of the walled folder.** The folder is mounted at its own
host path. The parent folders the box does not otherwise have are made as
empty read-only mounts, so a write to a parent fails instead of going to
the throwaway layer and vanishing.

**Links prepared by an earlier box.** A box can turn a folder inside its
wall into a link that leads elsewhere, and hope the next launch mounts
where the link leads. walls keeps a record of every folder it has walled
and every read-write mount it has given (`walls config walled`), and
treats all of them as places a box can write:

- A host `PATH` entry in such a place is followed through links only while
  it stays inside that place. One that leads out is skipped with a
  warning.
- A folder you ask for is refused when it is reached through a link in such
  a place. This is checked when the setting is made and at every launch.
- An image must be a file outside every such place.
- A path with a comma, colon, backslash, double quote or control character
  is never handed to Apptainer, which would split it into another mount.

**The host `PATH` mounts.** They widen what a box can read. A program in a
`bin` folder often needs the folder above it, and that folder can hold
secrets, such as `~/.cargo/credentials.toml` beside `~/.cargo/bin`. walls
mounts the folder above only for folders named in `path.parents` (default
`~/.pixi`), and mounts every other entry by itself.

*Stays open:* Apptainer resolves mount sources again when it starts, a
moment after walls looked. A link put in place in that moment is not
caught.

### Processes and signals

A box with its own process namespace sees only its own processes and
cannot signal any on the host. This needs a host that lets a user
namespace mount a new `/proc`. Some cluster front ends do not. There walls
starts no box. `walls doctor` tells you which kind of host you are on.

`walls run --no-private-pid` starts a box that shares the host's processes. In
such a box a program can list all host processes with their command lines
and can signal your own. Measured on one cluster with the kernel setting
`ptrace_scope` at 2: it could not read the environment of a host process
or reach files through one. On a host with a lower setting, expect that it
can.

The user namespace is also what keeps a box from reading host files
through `/proc/<pid>/root`.

### Kernel keyrings

The kernel keeps keys, such as a Kerberos ticket cache, in keyrings that a
process passes on to what it starts. A user namespace does not stop a box
from reading them. walls therefore replaces its own session keyring with a
new, empty one before it starts a box. If the kernel refuses that call,
walls starts no box. The same holds for `walls setup`,
`walls claude install`, `walls image pull` and `build`, and for the box of
a job. `launch.allow_shared_keyring` (for one folder or for all) allows a box with the shared
keyring, with a warning.

*Stays open:* a box can see that keys exist in your persistent keyring,
and their names, but cannot read them. Whether a box can read keys in the
user keyring was not measured: it was empty where this was tried.

### The environment

Apptainer runs with `--cleanenv`, and walls builds the environment it
gives Apptainer from a short list instead of passing your shell's. So:

- `APPTAINER_BIND`, `APPTAINERENV_X` and the like, set in your shell, have
  no effect on a box. A box cannot get a mount or a variable through them,
  and neither can its job.
- Variables reach the box only by name, through `shell.env_pass`. A name
  or value that cannot be handed over safely is left out with a warning.
  The names walls hands over by default are those of the terminal and its
  colours, and `SLURM_ACCOUNT`. That one is a name to read and nothing
  more: Slurm commands of a box are run by walls outside the box, with an
  environment walls builds itself and the account in `slurm.account`, and
  no `SLURM_*` variable of a box is carried into a job.
- The limit on jobs at once for all boxes together (`slurm.user_max_jobs`)
  counts per user of the cluster: live jobs submitted through another
  settings folder (`WALLS_HOME`) count too. The count of submissions a day
  is kept in the settings folder and counts those made through it.
- The proxy variables are passed, because a box on a host behind a proxy
  needs them. A value that holds a login (`http://user:password@...`) is
  not passed: a box reads its environment.

### The terminal

On many systems a program can put characters into the input of its
terminal. A box on your terminal could type a command and end itself, and
your shell would run it. walls gives the box a pseudo-terminal of its own
and copies input and output between the two. The box never holds the
terminal walls was started from. In the box, `tty` says `/dev/console`.

*Stays open:* what a box prints reaches your screen, so it can set the
window title and, where your terminal allows it, the clipboard.

### Programs walls runs on the host

walls itself runs a few programs outside any box: Apptainer, `bash` (for
your aliases and prompt), `git` (`walls push`), `unshare`, and an editor
(`walls config edit`). Your `PATH` often starts with an environment inside
the walled folder, where a box can put a program of any name. walls looks
these programs up through a `PATH` without the entries a box can write,
and gives each an environment built from a short list. It never starts a
box with an `apptainer` found in a folder a box can write.

At every launch walls warns when a folder on your host `PATH` can be
written by a box. walls runs nothing from there, but your own shell does.

### The walls installation

walls keeps a box in, so no box may be able to change walls. Before every
box walls checks that its Python, its own package, the `walls` command and
every folder Python loads modules from lie outside all places a box can
write, and that no read-write mount lies inside its installation.
Installed with pixi global, conda or `pip install --user`, that holds.
Installed in a project's own environment, walls refuses to start a box
once that project has been walled.

Start walls as `walls`, not as `python -m walls`: with `-m`, Python puts
the current folder first on its module path. walls refuses when it finds
that. `install.allow_writable` switches the check off, for developing
walls itself.

### A box left behind

A box that runs on after you believe it has ended is a route of its own.

- When walls is told to stop (TERM, HUP, the end of a Slurm job, a closed
  `tmux` or `screen` window), it tells every process in the box to stop
  and kills what is left after five seconds.
- When walls is killed with `kill -9` or by the kernel, it can do nothing.
  A guard process that walls starts beside every box holds a pipe from
  walls. When the pipe closes without the word that marks a normal end,
  the guard ends the box in the same way.

*Stays open:* a daemon in a box that shares the host's processes can
outlive both, and such a box can kill the guard. A walls that is stopped
(`kill -STOP`) ends nothing until it is continued.

### Slurm

A box has neither the Slurm commands nor the munge socket, so it cannot
reach Slurm. Without more, that is the whole cover. With `walls run --slurm`
walls gives controlled access through a broker, because an unrestricted
`sbatch` is a plain way out: a job runs outside any box, as you.

**The broker.** It is part of the walls process that stays beside the box.
It listens on a unix socket in a folder of its own on node-local storage,
mounted in the box at `/walls/slurm/run`. The box gets its own `sbatch`,
`squeue`, `scancel`, `sacct`, `sinfo` and `scontrol show job`, which only
pass their arguments to the broker. The broker:

- checks every option against a list and refuses any it does not know,
- builds the real command line itself, with `--export=NIL`, `--no-requeue`,
  one node, its own output file and a comment that marks the job,
- runs the real command outside the box, with a time limit and a bound on
  its output.

**A job runs in a box.** A job from a box does not run your script. It
runs `walls` on the compute node, which starts a box with the mounts
stored at submission and runs the script in there. The job's box has no
Slurm access. The job looks at its mounts again when it starts: if the
walled folder, a mount you asked for or the image has changed into a link
or is gone, the job does not start.

**Limits.** Jobs, submissions per day, time, CPUs, memory, array size,
partitions and account are bounded by settings a box cannot change. The
counts are kept per folder under a cap for all your folders. After each
submission the broker reads the job back from Slurm, and stops it before
it runs if Slurm gave it more than the limits allow.

**Several jobs together.** `sbatch --group FILE` submits the `sbatch`
lines of a file, all or none. The file and the scripts are read by the
program in the box and sent to the broker, as a single script is; the
broker opens no file a box names. Every line passes the same checks as a
single submission, and the lines together are held against the counts,
before anything is submitted. The broker then submits each line held,
under the same lock as a single submission and for at most six minutes,
reads each job back, and releases all of them with one command. When a
line fails on the way, the jobs before it are given up in the ledger, so
that their scripts never run, and cancelled; they were held, so none had
started. Each still counts as a submission. `%N` in `--dependency` names
the job of line N. The broker puts that job's id in when it submits the
line, and refuses the number it uses in between when the box writes it
itself. A job that stays held because walls ended before the release
counts as live for 30 minutes and is then given up by the next count.

**What a box learns.** `squeue` and `sacct` show your own jobs only, with
fields from a list: no command, working folder, script, output path or
comment, in the table and in `--json` alike. `scancel`, `scontrol show
job` and `walls-job-log` work only on jobs of the same walled folder.

**Refusals.** Slurm access is refused when walls, its Python, Apptainer or
the image lies where the box can write, and in a box that shares the
host's processes: such a box could signal the `squeue` and `sbatch` that
keep the limits. At each start with Slurm access walls measures, with a
program of the image, that the box really has a process namespace of its
own.

*Stays open:* the environment a box submits with is kept in plain text in
the job's record under `~/.walls/slurm` until the job is over; then the
values are removed and the names stay. If walls is killed between `sbatch`
and its answer, the job exists without a recorded id; the next box counts
it as live.

### git and pushing

A box can write `.git/config` and `.git/hooks` of the repository in its
folder, and git runs the commands they name. A `git push`, or even a
`git status`, typed there on the host can run what a box planted, with
your credentials.

`walls push` is the cover. It keeps a bare clone under `~/.walls/push`,
where no box can write, with the remote address you gave and never the one
in the walled repository. It copies the branch with a `file://` fetch,
which is served by `git upload-pack`, the part of git made to run on a
repository somebody else controls. Hooks and settings of the walled
repository play no part. It then lists the commits, points out changes to
files that a tool acts on by itself (`.github`, `.claude`, `.vscode`,
`.envrc`, `.gitmodules`, `.githooks`), asks, and pushes exactly the commit it showed.

A tag (`walls push --tag NAME`) is copied and checked the same way, and
the object that was shown is the one that is pushed. It has to lead
straight to a commit that a branch of the remote has, or the branch pushed
before it, so a tag cannot carry commits that were not listed. A tag of
that name on the remote is never replaced.

walls asks for a git with the security fixes of May 2024, and for a `.git`
that is a folder with all its parts inside the walled folder. A linked
worktree, a `.git` that is a link, a `commondir` file and an alternates
list that points outside are refused.

A submodule is pushed the same way, from a push clone of its own with an
address you gave (`walls push --setup URL --submodule PATH`). `.gitmodules`
and the submodule's settings are not read: the commit to push is the one
the fetched branch records, and where the submodule keeps its commits is
read from its `.git` file, which must name a folder inside the walled
folder that passes the same checks as the repository's own `.git`. The
commit is fetched by its id, checked, shown, and pushed before the branch.
If the submodule's remote has the commit already, nothing is read from the
walled folder for it.

The box never pushes, so it needs no credentials of yours.

*Stays open:* a submodule inside a submodule and Git LFS files are not
carried. walls does not warn when you run git on the host in a walled
repository, since walls is not running then. The git version check is a
floor: git's release notes for those fixes speak of clones, not of the
fetch walls does.

### Building images

Building a definition file runs it on your machine, as you. `%setup` and
`%pre` run outside any container, `%post` runs with your `/tmp`, processes
and network, and `%files` copies your files into the image. walls refuses
a definition file that lies where a box can write. With `--allow-box-file`
it shows the file and asks, and still refuses the sections that run on or
copy from the host. For a definition file of your own, it refuses sources
that lie where a box can write, until you pass `--allow-box-sources`.

### Files a box has written

This route walls cannot close. Anything in the walled folder may have been
written by the box, and it runs with your full rights when something on
the host runs it: a script, a `Makefile`, a notebook, a git hook, a
`.envrc`, a task in `pixi.toml`, editor settings, or the project
environment's own `python`. Treat the folder as one somebody else gave
you: look at what changed before you run things from it on the host, or
run them in a box too.

## The network

### What is open

A setup made by walls 0.4.7 or later limits the network with the relay
(below). Without that (`apptainer.network = host`, which is what an
earlier setup has until `walls setup` asks) the network is not walled in.
A box then shares the network namespace of its host, so a program in it
has the network reach you have there:

- the internet, directly or through the site's proxy,
- other machines of the site,
- every service that listens on the host's `localhost`, other users'
  services on a shared machine included,
- abstract unix sockets.

Two things can go wrong through it.

**The wall is broken from inside.** A service that acts for you without
asking who is calling does what the box tells it, outside the box. A
Jupyter server without a token runs code as you. A Dask or Ray scheduler
and many development servers do the same. The box connects to
`localhost`, and the write lands outside the walled folder.

**Your files leave.** A box can send anything it can read to any place it
can reach.

### What covers it today

- **`walls doctor`** has a `network:` line that names your own programs
  listening on the host, by program and port.
- **Credentials are not in the box.** SSH keys, tokens in your home and
  the keyring are not visible unless you mount them, so a box reaches
  services as an anonymous caller.
- **`apptainer.network = none`** (global) starts every box with
  `--net --network none`: no internet, no other machine, none of the
  host's `localhost` services. The box of a job a box submits has none
  either, so a box cannot get its network back through `sbatch`. The
  Slurm commands keep working, since they use a socket file. The proxy
  variables are left out, and `apptainer.extra_args` may not name a
  network option while the setting is `none`.

`none` closes both problems completely. Its cost is that an agent which
needs an API over the network, Claude Code included, cannot run in such a
box. `walls claude install --with-network` runs that one download with
network, after a question.

- **`apptainer.network = relay`** (global) is the setting in between: a
  box without network that can reach the hosts you list in
  `network.allow`, and nothing else. How it works is in the next section.

### The relay

With `apptainer.network = relay` a box is started with no network, as
under `none`, and walls runs a relay for it on the host:

- **A process of its own, beside the box.** walls starts the relay before
  the box and it ends with walls: it holds a pipe from walls and ends
  when the pipe closes, however walls went. It runs walls' own code with
  Python's standard library only.
- **A socket file is the only way to it.** The relay listens on a unix
  socket in a fresh folder of its own (mode 0700, in the temporary
  folder). The folder is made outside everything the box gets mounted and
  outside what any box can write. Two parts of it are mounted read-only in
  the box: `/walls/net/run` with the socket and nothing else, and
  `/walls/net/bin` with `walls-net`.
- **In the box, an ordinary proxy.** `walls-net`, a small perl program,
  listens on the box's own `127.0.0.1:3128` and passes each connection to
  the socket. The box's proxy variables point there, so programs that use
  an HTTP proxy work unchanged. `walls-net` holds no rule; a box that
  talks to the socket itself gains nothing.
- **The rule is on the host.** The relay takes one kind of request,
  `CONNECT host:port`, and carries it out only when `host:port` is an
  entry of `network.allow`, compared as text: no wildcards, no other port
  of a listed host, no IP address in place of a listed name. Plain http
  is refused (405), everything not on the list gets the same 403. The
  list is global; a box cannot change it, as it cannot write the
  configuration. `walls setup` fills it from presets (`walls.presets`),
  and `walls net allow` adds to it; these are named lists of hosts that
  the tools were seen to ask for, written into the list entry by entry,
  so the list shows every host and nothing else is allowed.
- **Onward through the site's proxy when the host has one**
  (`https_proxy`, else `all_proxy`), and never around it: if the proxy
  does not make the connection, the box gets a 502, not a direct
  connection. The proxy's own text does not reach the box, and a login in
  the proxy address stays with the relay: it is given to the relay over a
  pipe, so it is in no command line and no environment, and the box's
  variables hold no login.
- **Directly otherwise.** The relay resolves the name itself, refuses it
  when any of its addresses is loopback, private, link-local, an address
  of the host, or an IPv6 form that carries such an address, and connects
  to the address it checked, not to the name again. An IP address that
  you put on the list yourself is connected to as it stands.
- **Bounds.** 64 connections at once; a request must be complete within
  30 seconds; a connection that stands may stay open for long, as an API
  connection does.
- **A log of refusals.** What the relay did not carry out is written to
  `~/.walls/net/relay.log`, which no box is given, and shown by
  `walls net log`: the time, the walled folder, the target and the reason.
  The target is written only after it was read as a host and a port, so
  nothing else of what a box sent gets into the file: no path, no header,
  no request that could not be read. Each different refusal is written
  once per relay and at most 200 of them, and the file is moved aside at
  1 MiB, so a box cannot fill it. Connections that were made are not
  recorded.
- **Jobs.** The box of a job that a relay box submits has no network and
  no relay, as under `none`, and is not handed the box's proxy variables.
- **Refused** in a box that shares the host's processes
  (`--no-private-pid`), where the box could reach the relay process
  itself, when the image has no perl, and when the host's proxy is not an
  `http://` one. `apptainer.extra_args` may not name a network option.

**What the relay covers and what it does not.** It closes the first
problem: a box can no longer reach your own services or the site's
machines. It narrows the second and does not close it. Any allowed host
that takes uploads is a place to send files, and an API host is one, under
somebody else's key too. A box that must not be able to send anything away
needs `none`. The relay also trusts the site's proxy to connect to the
host it is asked for, and it carries https and other protocols that work
through `CONNECT`; `git` and `ssh` over port 22 work only where the
site's proxy passes that port and the program is told to use the proxy.

### Who decides what goes on the list

The relay passes a connection or refuses it; it cannot tell reading from
writing. So what is on the list decides where data can go, and what puts
entries there matters as much as the relay:

- **Presets hold hosts that packages are downloaded from**, and no host
  that is there to take uploads (`upload.pypi.org`, the upload side of
  anaconda.org). `github` is the exception and says so: a box can send to
  any GitHub account with a login it holds or was given, so it is asked
  for by name, default no, and is not part of what setup chooses.
- **`walls net allow` takes names on port 443 only.** An address on the
  list is connected to as it stands, also `127.0.0.1` and the cluster's
  own network, which is what the relay keeps a box away from. One refused
  request for `127.0.0.1:8888` in the log must not be one "yes" away from
  a box reaching your Jupyter server. `walls config add network.allow`
  still takes an address, typed in full.
- **What a box asked for is never offered for approval.** A box chooses
  the names in the log, and can choose one that reads like a trusted one
  (`api.anthropic.com.evil.example`). `walls net log --summary` sorts by
  name, shows names whole, says what walls knows about each, and names a
  command for presets only. `walls net allow` of a host in no preset says
  "not known to walls: anything Claude can read could be sent there" and
  asks, default no.
- **The text a box is given** (`/walls/info/info.txt`) names presets and
  `walls net allow HOST`, and tells the agent to say what the work needs
  and not to ask for more. That is advice to the agent; the question on
  the host is the control.
- **Installing and updating Claude Code** run in a box under the relay
  like any other. When the list lacks hosts the download needs, they are
  named and asked for, for that one box: the box runs programs from the
  box home, which an earlier box may have written.

### What a box is told about itself

Every box has `/walls/info` (read-only): `info.txt`, written from the
launch, and `bin/walls-info`, which prints it. Unless
`claude.instructions` is off, a folder with the one file `CLAUDE.md` is
mounted read-only at `/etc/claude-code`, where Claude Code reads
instructions for every session. None of this is a control: the mounts,
the relay and the broker are, and none of them reads these files. What
was looked at:

- **Text a box chose must not become instructions.** A box can make a
  folder with any name, and you may mount it later. `CLAUDE.md` is a
  constant of the walls version and holds nothing of a launch. In
  `info.txt` every value from outside walls (a path, an image name, a
  list entry) is in double quotes, with everything outside printable
  ASCII written as `\uXXXX`, and a value over 300 characters is not
  shown at all; a path that walls mounts cannot hold a double quote. The
  text says that quoted text is data. The text of a job's box is made
  before any job is submitted and holds nothing of a request.
- **A running box keeps its text.** The folders are in
  `~/.walls/info/<hash of their content>`, which no box is given. A
  folder is written under another name, renamed, and never changed;
  walls refuses to use one that does not hold what it wrote. A second
  box with other options gets another folder. Nothing removes them: they
  are a few kilobytes, and a job submitted today may start next week.
- **A box cannot change what the next box reads.** Both mounts are
  read-only folders, so a box can neither write the file nor put a
  `managed-settings.json` beside it. It can cover the mount for its own
  processes; that reaches no other box.
- **The box home is still a way to mislead a later box** of the same
  folder (of every folder, where the home is the shared one): a box can
  write `~/.claude/CLAUDE.md` or `~/.bashrc` there. That is why the instructions name a file to read, not a command
  to run (a shell function can take the name of any command, also one
  given by its full path), and why `walls-info` is `bash -p` with
  builtins only. What walls itself says is shown on the host by
  `walls run --dry-run`.
- **An agent asking for a limit to be lifted.** The text names the host
  commands, which an agent that was talked into something can repeat to
  you. It therefore says that the commands are yours to decide, that
  `--global` counts for every box, and to name one only when work you
  asked for needs it; in the box they change nothing, because the
  configuration is not there.

### Without a setting

- Do not run services that act without a token on a host where a box is
  running. Check with `walls doctor`.
- Run boxes on a compute node rather than a front end. On many clusters a
  compute node reaches the internet only through the site's proxy, and
  holds fewer of your long-running services.
- Use `apptainer.network = none` for work that needs no network, such as
  computation and jobs.
