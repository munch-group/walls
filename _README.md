# walls

`walls` runs Claude Code (or anything else) in an [Apptainer/Singularity](https://apptainer.org) container where **only the current folder is writable**. It is meant for large shared file servers, where you, and so any agent you start, can write to many files that belong to many people.

```bash
cd /faststorage/project/my-analysis
walls            # bash in a box; the folder is at the same path. Now run: claude
```

## What the box can and cannot touch

| Host | Inside the box |
| --- | --- |
| Current folder | read-write at its own path (or at `/work`, see `mounts.workdir`) |
| `$HOME` | `~/.walls/home` (shared by all boxes; holds the Claude Code install and login) |
| `/tmp`, `/var/tmp` | private per folder, kept in `~/.walls/work/<folder>-<hash>` |
| Extra folders (`--ro`, `--rw`, `mounts.*`) | at their real paths, read-only unless asked otherwise |
| Host `PATH` (unless turned off) | read-only, at the real paths; for an entry ending in `/bin`, the whole folder above it |
| Everything else on the host | not mounted (`--contain --no-mount hostfs,bind-paths`) |
| Host processes | not visible and not signalable from inside the box (see below) |

The main goal is to shield the rest of the file system from Claude sessions. Shielding boxes from each other matters less: they share `~/.walls/home`, so one box can read what another left there.

To make that boundary hold, walls refuses to:

- wall in `/` or your home folder,
- give write access to a folder that contains walls' own folders (claude home, scratch, images, config).

All configuration lives in `~/.walls/config.toml`, outside any walled folder. Settings for a single folder are stored there too, under `[folders."<path>"]`, so nothing running inside a box can change what the next box may see.

## Install

```bash
pip install git+https://github.com/munch-group/walls   # or, once released: conda install -c munch-group walls
walls setup                # creates ~/.walls, pulls the image, installs Claude Code
walls doctor               # checks that everything is in place
```

If the default image is missing, `walls setup` asks whether to pull `docker://mcr.microsoft.com/devcontainers/base:ubuntu26.04` as the image `ubuntu`. If your home quota is small, point `APPTAINER_CACHEDIR` and `APPTAINER_TMPDIR` at a scratch disk first.

### Upgrading from 0.3.x

Jobs that a box of 0.3.x submitted and that start after the upgrade run: tried with a job held by a dependency, in both directions (a job of 0.3.4 started by this version, and a job of this version started by 0.3.4). Such a job starts with the mounts and the image stored at its submission. This version checks them again at the job's start, so a job whose image lies in a walled folder, or whose mounted folder has become a link or is gone, does not start and says so in `walls-job-log`. The simple way: let the pending jobs of your walled folders finish or cancel them, end running boxes, then upgrade.

Going back is limited: 0.3.4 refuses to start on a `~/.walls/config.toml` that holds a setting it does not know (`apptainer.network`, `push.allow_old_git`, `path.parents` and the other new ones), so remove those first.

### Where walls keeps its files

Everything is in one folder, `~/.walls`:

| Path | Holds |
| --- | --- |
| `~/.walls/config.toml` | all settings |
| `~/.walls/home` | `$HOME` inside every box |
| `~/.walls/work` | a scratch folder per box |
| `~/.walls/images` | the `.sif` images |
| `~/.walls/cache` | what walls remembers about images |

Set `WALLS_HOME` to keep the whole folder somewhere else, or move a single part with `paths.home`, `paths.work` or `paths.images` (for example the images to a scratch disk). To uninstall, close all boxes and delete the folder; that also removes the Claude Code install and login kept in `~/.walls/home`.

Earlier versions kept these in `~/claude-home`, `~/claude-work`, `~/.config/walls` and `~/.local/share/walls/images`. If any of these exist, `walls setup` offers to move them into `~/.walls`; if you decline, it sets up a fresh `~/.walls` and leaves them unused. A folder whose location you had set yourself stays where it is.

## Usage

```bash
walls                              # interactive bash in a box
walls /data/ref /data/db           # ...plus read-only access to these folders
walls --rw ../shared-results       # ...plus read-write access to this one
walls -- claude                    # run a command instead of a shell
walls --no-host-path --aliases     # one-off: no host PATH, import bash aliases
walls --dry-run                    # print the apptainer command and rcfile, start nothing
```

### Images

```bash
walls image pull                                   # image.source, named 'ubuntu'
walls image pull docker://ubuntu:24.04 --name plain
walls image build my.def --name custom --fakeroot
walls image list
walls image use ubuntu [--global]                  # default for this folder, or for all boxes
walls image rm ubuntu
```

### Claude Code

```bash
walls claude install     # official installer, run inside a box with HOME=~/.walls/home
walls claude update
```

These, and `walls setup`, run in a box of their own and so follow `apptainer.private_pid`. On a host that refuses a box its own process namespace (a cluster front end), run them on a compute node or add `--no-private-pid`:

```bash
walls setup --no-private-pid
```

### Configuration

```bash
walls config show [--effective] [--global | --folder DIR]
walls config get  shell.import_aliases
walls config set  path.mount_host_path false            # only for the current folder
walls config set  shell.import_aliases true --global    # for all folders
walls config add  mounts.ro /faststorage/project/ref
walls config remove mounts.ro /faststorage/project/ref
walls config unset path.mount_host_path
walls config set  mounts.ro /data/ref --folder ~/proj   # for another folder
walls config folders [--prune]                          # folders with their own settings
walls config edit                                       # $EDITOR, validated afterwards
```

Settings are applied in this order, each overriding the one before:

1. built-in defaults
2. global settings
3. the current folder's settings
4. command-line flags

List settings (such as `mounts.ro`) from different levels are combined rather than replaced.

| Key | Default | Meaning |
| --- | --- | --- |
| `paths.home` | `~/.walls/home` | `$HOME` inside every box (global only) |
| `paths.work` | `~/.walls/work` | per-box scratch (global only) |
| `paths.images` | `~/.walls/images` | where named `.sif` images live (global only) |
| `image.default` | `ubuntu` | image name or `.sif` path |
| `image.source` | `docker://mcr.microsoft.com/devcontainers/base:ubuntu26.04` | what `walls image pull` fetches when given no source |
| `image.source_name` | `ubuntu` | the image name that pull is stored under |
| `apptainer.binary` | `auto` | `apptainer`, falling back to `singularity` |
| `apptainer.private_pid` | `true` | give the box its own process and IPC namespaces (`--pid --ipc`); no box is started on hosts that refuse this |
| `apptainer.extra_args` | `[]` | extra arguments passed to `apptainer exec`; only arguments that do not add or change a mount are accepted (such as `--nv`, `--hostname`, `--memory`; `walls config set apptainer.extra_args` lists them when it refuses one). Use `mounts.ro` and `mounts.rw` for mounts |
| `mounts.ro` / `mounts.rw` | `[]` | extra folders, mounted at their real paths |
| `mounts.workdir` | `host` | where the walled folder is mounted: `host` for its real host path, or an absolute path such as `/work` |
| `shell.import_aliases` | `false` | copy the aliases from your host `bash` into the box |
| `shell.import_color_aliases` | `true` | copy only the host aliases that add a colour option, such as `ls='ls --color=auto'` |
| `shell.prompt` | `host` | `host` gives the box the prompt (`PS1`) of your host `bash`; anything else is used as the `PS1` itself |
| `shell.prompt_prefix` | magenta `[walls]` | put in front of the prompt; `$BOX` in it is the name of the walled folder |
| `shell.env_pass` | `TERM`, `COLORTERM`, `LS_COLORS`, `GREP_COLORS`, `GCC_COLORS`, `CLICOLOR`, `CLICOLOR_FORCE`, `NO_COLOR`, `FORCE_COLOR` | host environment variables passed into the box |
| `path.mount_host_path` | `true` | mount the host `PATH` read-only and append it to the box `PATH` |
| `install.allow_writable` | `false` | start boxes even when walls itself is installed where a box can write (global only; for developing walls) |
| `launch.allow_shared_keyring` | `false` | start boxes on a host where walls cannot give them a session keyring of their own (global only) |
| `slurm.allow_shared_pid` | `false` | give Slurm access also to a box that shares the host's processes (global only) |
| `apptainer.network` | `host` | `none` starts every box, and the box of every job from a box, without network (global only) |
| `push.allow_old_git` | `false` | let `walls push` run with a git older than the security release of May 2024 (global only) |
| `path.parents` | `~/.pixi` | folders in which a `PATH` entry `.../bin` gets the folder it lies in mounted too (global only) |
| `path.exclude` | `/bin`, `/sbin`, `/usr/*`, ... | `PATH` entries never mounted (the image provides these) |

**Prompt.** A box shows the prompt of your host shell with a magenta `[walls]` in front. walls reads `PS1` from `bash -ic` on the host at every start. A prompt that runs commands (`$(...)` or backticks, as git status prompts do) is replaced by `\w\$ `, because what it calls is usually missing in the box. A prompt that the host builds in `PROMPT_COMMAND` (starship and similar) is not mirrored either: the box gets whatever `PS1` is before that runs.

**Aliases.** With `shell.import_aliases`, walls reads the aliases that `bash -ic 'alias -p'` reports on the host. They are defined in the box after `~/.walls/home/.bashrc` has been sourced. An alias that refers to a host path only works if that path is mounted.

**Colours.** A box colours command output the way your host terminal does. The colour variables in `shell.env_pass` are passed in, and with `shell.import_color_aliases` (on by default) walls copies the host aliases that only run a command with a `--color` option, such as `ls='ls --color=auto'` or `ll='ls -l --color=auto'`. Other aliases are left out unless `shell.import_aliases` is on. `walls --no-aliases` starts a box without any host aliases. Colour settings kept in files in your host home, such as `~/.gitconfig` or `~/.dircolors`, are not copied.

**Working directory.** By default (`mounts.workdir host`) the walled folder is mounted at its own host path and that is the box's working directory, so an absolute path is the same inside and outside the box and tools that print or store paths behave the same way. Any parent folders the box does not already have are created as empty **read-only** mounts, so a stray write to a parent fails with "Read-only file system" rather than silently going to the box's throwaway overlay and vanishing when the box closes. walls cannot do this when the real path sits under a system directory the box provides itself (such as `/tmp`, `/usr` or `/opt`), or where it would hide the box home or Claude Code's install. It then starts no box and says why; it does not fall back to another mount point. To mount the folder at a fixed path instead, run `walls --workdir /work` for one run or `walls config set mounts.workdir /work` to keep it for that folder. With a fixed path, every such folder has the same path in the box, and tools that store settings per path (Claude Code keeps its sessions that way, in the shared box home) cannot tell the folders apart.

**Host PATH.** By default the folders on your host `PATH` are mounted read-only in the box and appended to its `PATH`, so the programs you have on the host are there in the box too. `walls --no-host-path` starts a box without them, and `path.mount_host_path false` turns this off for good. The `PATH` is the one of the shell that starts `walls`, so an environment activated there is part of it. This widens what a box can **read**: everything in the mounted folders, not only the programs. A program in a `bin` folder often needs the folder that `bin` lies in: a conda environment's `bin/python` needs the environment's `lib/`. Mounting that folder also shows the box everything else in it, such as `~/.cargo/credentials.toml` beside `~/.cargo/bin`. So walls mounts it only for the folders named in `path.parents`, by default `~/.pixi`: an entry `.../bin` that lies in a named folder, or deeper inside one, gets the folder it lies in; every other entry is mounted by itself. When an entry comes without its folder, walls says so once per walled folder, and `walls doctor` lists each with the command that names it, for example `walls config add path.parents ~/miniconda3 --global`. The setting is global only. To keep `~/.pixi` itself out of boxes, add it to `path.exclude`. Run `walls --dry-run` to see what is mounted. The folder is never used if it is `/`, a top-level folder, or your home folder. The mounts are read-only, so installing into them from a box fails (for example `pixi global install` when `~/.pixi` is mounted). Host entries are appended after the box's own `PATH`, so the image's tools win. A `PATH` entry inside the walled folder, such as the `bin` of a pixi or conda environment kept in the project, needs no mount of its own: it is added to the box `PATH` at the path the folder has in the box (under `/work` with `mounts.workdir /work`, where an environment that stores its own path may still not run). Every skipped entry is reported at each start: an entry is skipped with a warning if mounting it would hide something in the box home, e.g. `~/.local`, where Claude Code is installed. An empty folder in the box home does not count: the container runtime leaves one behind as the mount point.

**glibc.** A host program runs in the box only if the image's glibc is at least as new as the one the program was built for. When a box starts with host `PATH` mounts, walls warns if this machine's glibc is newer than the image's. `walls doctor` goes further and lists each mounted host program that needs a newer glibc than the image has. The image's glibc version is read once per image file and remembered in `~/.walls/cache/image-glibc.json`. Only glibc is checked: a host program can still fail in the box because a shared library it needs is not mounted.

**The walled folder.** The wall protects what is outside the folder, not the folder from what happens in it. A program in a box can change anything in the walled folder and in every folder mounted read-write, and whatever it leaves there runs with your full access when you later run it on the host. That goes for scripts, a `Makefile`, notebooks and task definitions, and also for git: a hook in `.git/hooks` or a setting in `.git/config` is run by ordinary `git` commands, and a shell prompt that shows git status is enough to trigger one. So after a box has worked in a folder, treat the folder's contents as you would code from someone else: look at what changed (`git status`, `git diff`) before you run it on the host, and note that `git diff` does not show changes inside `.git`. The same holds for `~/.walls/home`, which every box can write to: walls only ever runs what is in it inside a box.

**Processes.** A box gets its own process and IPC namespaces (`--pid --ipc`): it sees only its own processes and cannot signal any on the host. This needs a host that lets a user namespace mount a new `/proc`. A host refuses when files are mounted over parts of `/proc`, as on some cluster front ends. On such a host walls starts no box and says why; it does not fall back to a weaker box. Start the box on a host that allows it instead, for example a compute node with `srun --pty walls`. `walls doctor` tells you whether the current host allows it.

To start a box on such a host anyway, switch the separation off with `walls --no-private-pid` or `apptainer.private_pid false`. A program in that box can list all host processes with their command lines and send signals to (and so kill) your own host processes. It also shares the host's SysV shared memory. On this cluster it could not read the environment of a host process or reach files through one (the kernel setting `ptrace_scope` is 2 here; on a host where it is lower, expect that it can). There is no in-between that works: a box without any `/proc` hides the host's processes, but Claude Code does not start in it, and the host's `/proc` mounted into a box with its own process namespace still shows all host processes. So on such a host there is no box as safe as one on a compute node.

**User namespace.** walls always starts Apptainer in a user namespace (`--userns`) and fails if the host does not allow that; it never uses Apptainer's setuid mode. The user namespace is what keeps a box from reading host files through `/proc/<pid>/root`.

**Keyrings.** A box gets a new, empty session keyring. The Linux kernel keeps keys, such as a Kerberos ticket cache (`KEYRING:persistent`), in keyrings that belong to a process and are passed on to what it starts, and the user namespace does not stop a box from reading them. So walls replaces its own session keyring with an empty one before it starts the box. If the kernel refuses that (no keyring support, or the call is filtered, as in some containers), walls does not start the box: it would share the keyring of your shell. The same holds for `walls setup`, `walls claude install`, `walls image pull` and `build`, and for a job a box submits, which then fails on its node with the reason in its log. `walls doctor` says when a host is like this. To start boxes there with the shared keyring and a warning, run `walls config set launch.allow_shared_keyring true --global`. The box can still see that keys exist in your persistent keyring, and their names, but cannot read them.

**Network.** The network is not walled in. A box shares the host's network, so a program in it has the same network reach as you have on that host: the internet, other machines on the local network, every service that listens on the host's `localhost` (on a shared machine that includes other users' services), and abstract unix sockets. This breaks the wall if one of those services acts for you without asking who is calling, such as a Jupyter server without a token, a Dask or Ray scheduler, or a development server. Do not run such services on a host while a box is running there; `walls doctor` names your own programs that listen on the host it runs on. Files that hold credentials for services, such as SSH keys and Jupyter tokens, are not visible in a box unless you mount them.

**A box without network.** `walls config set apptainer.network none --global` takes the network away from every box: no internet, no other machine, none of the host's `localhost` services. The box of a job that a box submits has none either, so a box cannot get its network back through `sbatch`. The Slurm commands in a box keep working (they use a socket file), and so do programs that talk to themselves over `localhost` inside the box. An agent that needs an API over the network cannot run in such a box; there is no way yet to let one address through. The setting is global only: all boxes share one box home, so with the setting for one folder alone its agent could leave a script there that the next box of another folder runs with network. A box that is running, and a job that is already submitted, keep their network when the setting is turned on. `walls claude install` and `walls claude update` need the network and refuse without it; `--with-network` runs that one box with network after a question, because it runs programs from the box home. `apptainer.extra_args` may not name `--net`, `--network`, `--network-args` or `--dns` while the setting is `none`.

**Files a box has written.** walls limits what a box can do while it runs. It cannot protect you from files the box wrote once you use them outside a box: anything in the walled folder may have been written or changed by the box, and it runs with your full rights when something on the host runs it. This happens without you choosing it more easily than it seems. Examples are a program in a folder on your host `PATH` (a pixi or conda environment of the project that is activated in your shell: the box can put a `git` there), git hooks in `.git/hooks`, a `Makefile`, a `.envrc` read by direnv, tasks in `pixi.toml`, editor settings such as `.vscode`, and the project environment's own `python`. Treat the folder as you would treat one somebody else has given you. To be safe, look at what changed before you run things from it on the host, or run them in a box too. walls itself takes one precaution here: it never starts a box with an `apptainer` or `singularity` found in a folder a box can write to; one there is passed over for the next on `PATH`.

**Pushing from a walled repository.** The repository in a walled folder is such a case: a box can write its `.git/config` and `.git/hooks`, and git runs the commands they name, so a `git push` or even a `git status` typed there on the host can run what a box planted, with your credentials. Do not run git in a walled repository on the host. Use `walls push` instead. Once per folder, `walls push --setup git@github.com:you/project.git` makes a separate bare clone under `~/.walls/push`, where no box can write; the address is the one you give, never the one in the walled repository. After that `walls push BRANCH` copies the branch into that clone, lists the commits that are not on the remote, points out changes to files that GitHub, an editor or a tool acts on by itself (`.github`, `.claude`, `.vscode`, `.envrc`, `.gitmodules` and the like), asks, and pushes exactly the commit it showed. With `walls push BRANCH COMMIT` nothing is pushed unless the branch is at that commit, which is how you hold a session in a box to the hash it reported. The copy is a `file://` fetch, served by `git upload-pack`, the part of git that is made to be run on a repository somebody else controls: hooks and settings of the walled repository play no part in it. walls asks for a git with the security fixes of May 2024 (2.45.1 or newer, or a patched older line from 2.39.4 on; `push.allow_old_git` for a distribution that patched its own), and for a `.git` that is a folder with all its parts inside the walled folder: a linked worktree, a submodule's folder, a `.git` that is a link, a `commondir` file and an alternates list that points outside are refused, since git would follow them to another repository of yours. With Git LFS the pointer files are pushed and the large files are not; a submodule's own commits are not pushed either. Do both yourself from a clone outside the box. A branch whose remote has commits the walled branch does not build on is refused; merge in the box first. This keeps credentials out of the box as well: the box never pushes. The push clone is not mounted in the box, not even read-only, so a box does not get other people's commits from it. walls does not warn when git is run on the host in a walled repository: walls is not running then. It does not review the changes for you: what is in the commits reaches the remote once you say yes.

**What is mounted.** Boxes share one box home, so a box in one folder can prepare something that the next box, in any folder, meets. walls therefore keeps a record of every folder it has walled and every read-write mount it has given (`walls config walled`), and treats all of them as places a box can write:

- A host `PATH` entry in such a place is followed through links only as long as it stays inside that place. One that leads out (`env/bin` turned into a link to `~/.ssh`) is skipped with a warning. Links of your own before that, such as `~/proj` to a project folder, are followed.
- A folder you ask for (`--ro`, `--rw`, `mounts.ro`, `mounts.rw`, `--folder`) is refused when it is reached through a link in such a place; the message gives the real path, which you can use if that is the folder you mean. This is checked when the setting is made and at every launch.
- An image must be a file outside every such place. Keep images in the images folder; `walls --image ./env.sif` in a walled folder is refused.
- A path with a comma, colon, backslash, double quote or control character is never handed to Apptainer, which would split it: a `PATH` entry is skipped, anything you asked for is refused.
- `/run/munge`, Slurm's run folders and `~/.walls` are never mounted, nor a folder in or around them.
- A job submitted from a box looks at its mounts again when it starts. A `PATH` folder that has become a link is left out, with a line in the job's log; if the walled folder, a mount you asked for or the image has changed, the job does not start.

**Building images.** `walls image build FILE --name NAME` hands a definition file to Apptainer, and building a definition file runs it on your machine as you: `%setup` and `%pre` run outside any container, `%post` runs with your `/tmp`, your processes and your network, and `%files` copies your files into the image. A definition file that lies where a box can write may have been written by the box, so walls refuses it. If you have read it and want to build it, `--allow-box-file` makes walls show the file and ask; even then it refuses `%setup`, `%pre`, `%files`, `%appfiles`, a `Bootstrap:` other than `docker`, `oras` or `library`, and a `From:` that names a local path. For a definition file of your own elsewhere, walls refuses when it copies from, or starts from, a place a box can write (a box could have replaced `environment.yml` by a link to one of your key files), until you pass `--allow-box-sources`.

**Where walls is installed.** walls keeps a box in, so no box may be able to change walls. Before every box walls checks that its Python, its own package, the `walls` command and every folder Python loads modules from lie outside all places a box can write, and that no read-write mount lies inside its installation. Installed with pixi global, conda or `pip install --user`, that is the case. Installed in a project's own environment, walls refuses to start a box, in every folder, once that project has been walled. `walls config set install.allow_writable true --global` switches the check off; that is meant for developing walls itself. Start walls as `walls`, not as `python -m walls`: with `-m`, Python puts the current folder, the one about to be walled, first on its module path. walls refuses when it finds that, before it loads anything from outside Python's standard library, but a module planted there under the name of one of the standard library's would already have been loaded.

**Programs walls runs on the host.** Besides Apptainer, walls starts `bash` (once per launch, for your aliases and prompt), `git` (`walls push`), `unshare` and an editor (`walls config edit`) outside any box. Your `PATH` often starts with an environment inside the walled folder, where a box can put a program of any name. So walls looks these programs up through a `PATH` without the entries a box can write, and gives each of them an environment built from a short list (home, user, locale, terminal, `TMPDIR`; for git also the ssh agent, askpass and proxy variables; for Apptainer its cache and temporary folders and the proxy variables). Three things follow:

- `APPTAINER_BIND`, `APPTAINERENV_X` and the other variables of the container program that are set in your shell have no effect on a box. Use `mounts.ro`, `--ro` and `shell.env_pass`. `walls doctor` lists the ones it finds.
- `GIT_SSH_COMMAND` and `GIT_CONFIG_*` do not reach the git of `walls push`. Put such settings in `~/.gitconfig` or `~/.ssh/config`.
- An alias or prompt that depends on a variable or a `PATH` entry walls leaves out can come out differently in the box than in your shell. If `EDITOR` names a program in a folder a box can write, `walls config edit` refuses and starts nothing else.

**The terminal.** A box never holds the terminal you started walls from. On many systems a program can put characters into the input of its terminal, so a box on your terminal could type a command and end itself, and your shell would run the command. walls gives the box a terminal of its own (a pseudo-terminal) and copies what you type and what the box prints between the two; a box started without any terminal has none. Output you redirect (`walls -- cmd > file`) is not touched. Two things follow: Ctrl-Z suspends the program in the box, not walls; and what a box prints still reaches your screen, so it can set the window title and, where your terminal allows it, the clipboard.

**Ending a box.** A box ends when its command or shell ends, and walls exits with the same exit code. Ctrl-C goes to the program running in the box, not to walls. If walls is told to terminate (`kill`, the end of a Slurm job) or its terminal goes away, it tells every process in the box to stop, and kills what is still there after five seconds. Apptainer alone does not do this: an interactive shell ignores a request to terminate, and the box would run on unseen. Under `srun --pty walls` Slurm ends everything in the job as well when the terminal closes. A process that has made itself a daemon inside a box started with `--no-private-pid` can still outlive it; with the default, a box with its own process namespace, nothing can. If walls itself is killed with `kill -9`, or by the kernel when memory runs out, it can do none of this. A small guard process that walls starts beside every box then ends the box in the same way. The guard is for accidents: a box started with `--no-private-pid` can kill the guard as it can kill walls, and a walls that is stopped (`kill -STOP`) ends nothing until it is continued. Under `tmux` and `screen` a box ends when its window is closed or the server is killed.

**Slurm.** A box cannot reach Slurm: it has neither the commands nor the munge socket. With `walls --slurm` (or `walls config set slurm.enabled true`) walls gives it controlled access instead. walls then stays running beside the box as a broker, and the box gets its own `sbatch`, `squeue`, `scancel`, `sacct`, `sinfo` and `scontrol show job`, which pass their arguments to the broker. The broker checks every request, builds the real command line itself, and refuses any option it does not know. A job submitted this way does not run your script directly: it runs `walls` on the compute node, which starts a box with the same mounts as the box that submitted it and runs the script in there, so a job can write only where the box could. The job's box has no Slurm access. The limits are set in the walls configuration, which a box cannot change: `slurm.max_jobs` (pending and running jobs from the boxes of the folder, array tasks counted, default 4), `slurm.max_submissions_per_day` (20), `slurm.max_time` (15 minutes), `slurm.max_cpus` (1) and `slurm.max_mem` (1G) per job, `slurm.max_array` (4), `slurm.partitions` (empty: only the cluster's default partition) and `slurm.account`. The defaults are deliberately small; raise them for a folder with, for example, `walls config set slurm.max_time 04:00:00`. A box keeps the limits it was started with. The two counts are kept per folder, under a cap for all your folders together: `slurm.user_max_jobs` and `slurm.user_max_submissions_per_day`, set globally, by default (`auto`) the largest value the folder setting has anywhere in your configuration. The folder limits keep order between your folders and are no wall between boxes: all boxes share one home folder, so a box can get jobs counted under another folder; the caps for all folders are what bounds a box. In a box, `walls-limits` prints the limits and what is left of them, and a refused `sbatch` says on one line of stderr whether to wait (`walls: refused (later): `, exit code 75), wait until the next day in UTC (`tomorrow`, 76) or give up (`never`, 77), or that walls cannot tell whether a job exists (`walls: unknown: `, 74); with `sbatch --wait` the exit code is the job's own, so go by the line. `walls-limits` shows the box your totals over all walled folders, not only its own folder's. A submission that walls gave up on because Slurm did not answer, and that Slurm took all the same, stays pending until the next submission from a box cancels it, or until it starts and exits with 1 without running anything. Several jobs that only make sense together are submitted with `sbatch --group FILE`: FILE holds one `sbatch` command line per line (its options and a script or `--wrap`; empty lines and lines starting with `#` are passed over), and either all lines are submitted or none. walls checks every line and the sum of the lines against the limits before anything is submitted, submits each line held, and releases them together once Slurm has taken them all; if a line fails on the way, the lines before it are stopped before they run (they still count as submissions) and the answer names the line. A line can wait for an earlier one with `--dependency=afterok:%1`, where `%1` is the job of line 1. On success one job id per line is printed, in order. `sbatch --test-only --group FILE` checks the same and asks Slurm about each line without submitting. Beside `--group` only `--parsable` and `--test-only` may stand; a line may not use `--wait`. A group has at most 32 lines, and its file and scripts together at most 8 MiB. When Slurm answers so slowly that the lines cannot all be submitted within six minutes, the group is refused (later) and what was submitted of it is stopped. What differs from plain Slurm: only single-node batch jobs; no `srun`, `salloc` or GPUs (`sbatch --wait --wrap 'command'` runs one command and returns its exit code); of `scontrol` only `show job`, and not its one-line output (`--oneliner`); `sbatch --wait` looks at the job every 5 to 30 seconds, so it can return up to half a minute after the job has ended; `squeue` and `sacct` show your own jobs only, all of them, with the fields on a list in walls (ids, names, state, times, resources, partition, account, QOS, reason, nodes, exit code): no job's command, submit line, working folder, script, output paths or comment, also not in `--json`; `--yaml` is refused, and so is a `sacct` field name so short that it could stand for a hidden field (`s`). `scancel`, `scontrol show job` and `walls-job-log` work only on jobs submitted from a box of the same walled folder. A job that walls 0.3.x submitted has no folder on record; any box may handle it for `slurm.keep_days` days after the first box of this version, after that only you on the host; mail options are ignored; `module load` does not work in a job's box; and messages from Slurm about a job (time limit reached, out of memory) are not in the job's output file but shown by `walls-job-log JOBID`. On the host, `walls slurm jobs` lists the jobs boxes have submitted, `walls slurm log` shows every request with what was refused and why, and `walls doctor` says whether Slurm access works for the current folder. The record of a job (its script, environment and Slurm's messages) is kept under `~/.walls/slurm` for `slurm.keep_days` days (14) after submission; `walls slurm prune` removes old ones at once. A record holds the variables the box had when it submitted, with their values; once the job is over walls removes the values and keeps the names (at the next start of a box with Slurm access, or with `walls slurm prune`). The arguments given to the job's script stay in the record. A job keeps its work folder and its variables in the job's `TMPDIR`; where a site gives jobs no `TMPDIR` of their own, they are in a folder walls makes under `/tmp` and stay there after the job. Slurm access is refused if walls itself, its Python, Apptainer or the image lies inside a folder the box can write to. `~/.walls` and the walls installation must be at the same path on the compute nodes. A box that shares the host's processes gets no Slurm access: on a host where a box cannot have a process namespace of its own (a cluster front end, typically; see "Processes" above), `walls --slurm` refuses to start, because such a box could signal the `squeue` and `sbatch` that walls runs to keep the limits. Start the box on a compute node (`srun --pty walls`), or without Slurm access (`walls --no-slurm`). At each start with Slurm access walls first measures, with a program of the image, that a box really gets a process namespace of its own, and refuses when it does not. To allow Slurm access in a box that shares the host's processes anyway, run `walls config set slurm.allow_shared_pid true --global`; walls then warns at each start.

The proxy variables of the shell that starts walls (`http_proxy`, `https_proxy`, `ftp_proxy`, `all_proxy`, `no_proxy`, in both spellings) are set in the box too: Apptainer passes them on, and on a host that reaches the internet only through a proxy a box needs them. One exception: a value with a login in it, such as `http://user:password@proxy:3128`, is not passed, because a box reads its environment. walls says so at the start and names the variable. There is no setting to pass it anyway; give the proxy without a login. A job that a box submits gets the variables its box had when it submitted, the proxy variables among them.

**Time zone.** A box, and the box of a job it submits, gets the time zone of the host as `TZ` (from your `TZ`, else from `/etc/localtime`), so dates and log times read the same inside and outside. An image without time zone files stays on UTC. The daily Slurm limits count by UTC days whatever the zone.

## How it works

`walls` resolves the settings, then writes a small bash rcfile to `~/.walls/work/<box>/walls.bashrc`, which is mounted read-only at `/walls/bashrc`. That rcfile sources `~/.walls/home/.bashrc` and then sets the prompt, `PATH` and aliases. Finally walls runs the command below as a child process and stays beside it until the box ends, so that it can end the box when it is told to terminate or loses its terminal (see "Ending a box"):

```bash
apptainer exec --userns --contain --cleanenv --pid --ipc --no-mount bind-paths,hostfs \
  --home ~/.walls/home:/home/$USER --workdir ~/.walls/work/<box> --writable-tmpfs \
  --bind $PWD:$PWD:rw --pwd $PWD --bind <extra mounts> <image>.sif bash --rcfile /walls/bashrc -i
```

Run `walls --dry-run` to see the exact command for the current folder.
