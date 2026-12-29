# Checks that need a real box

These scripts start real boxes (and some submit real jobs). They are not run
by `pixi run test`. Each takes a folder to work in and makes its own
`WALLS_HOME` there, with its own images folder: nothing of `~/.walls` is
written. They run walls from this checkout's `src` with `python -P`.

    test/cluster/all.sh DIR                   # most of the checks below in one go: five Slurm jobs side by side and the front end's own; a line for each in cluster-logs-<name of DIR>/summary.log (front end, in tmux; DIR new)
    test/cluster/setup.sh DIR                 # WALLS_HOME, a copy of an image, a walled folder
    python test/cluster/terminal.py DIR       # a box cannot type into the terminal walls runs on
    python test/cluster/mounts.py DIR         # a box does not get mounted what another box linked to (fresh DIR)
    python test/cluster/hostprograms.py DIR   # nothing a box planted is run on the host; APPTAINER_BIND has no effect (fresh DIR)
    python test/cluster/selfinstall.py DIR    # no box from an installation of walls that a box can write (fresh DIR)
    python test/cluster/nonetjob.py DIR       # apptainer.network = none holds in a box and its job (compute node, two test jobs, fresh DIR)
    python test/cluster/nonetwork.py DIR      # feasibility: a box without network and a relay through a socket file (fresh DIR)
    python test/cluster/pathparents.py DIR    # the folder a PATH entry lies in is mounted only when named (fresh DIR)
    python test/cluster/ending.py DIR [pid] [term]  # B3: what is left of a box when walls ends by TERM, HUP, KILL, tmux, screen (pid: on a compute node)
    python test/cluster/sharedhost.py DIR [pid]     # B3: what a box sees of the host's processes, IPC and cgroup (counts and yes or no only)
    python test/cluster/twoledgers.py DIR_A DIR_B   # C9: two ledgers with the same job numbers leave each other's jobs alone (compute node, two test jobs)
    python test/cluster/perfolder.py DIR        # C14: scancel, scontrol and the job log per walled folder; squeue and sacct fields (compute node, one test job)
    python test/cluster/listeners.py DIR [pid]    # B6: the user's own listeners, and whether a box connects (nothing is sent; see the skip list in the script)
    python test/cluster/pushkinds.py DIR        # B8: walls push with LFS, a submodule, a linked worktree, a linked .git (local remotes, own HOME; no box)
    python test/cluster/images.py DIR [PART ...]   # B4: setup from nothing, pulls, an interactive shell, an older image, the keyring refusal (compute node, 100 minutes allowed, downloads)
    python test/cluster/review3.py DIR            # B2: the fixes of the third Slurm review from a box (compute node, four short test jobs)
    python test/cluster/upgrade.py DIR OLD_SRC NEW_SRC   # B10: a job submitted by one version, started by the other (compute node, two test jobs)
    python test/cluster/untried.py DIR [PART ...]  # B9: pseudo-terminal cases, a mount changed before a job starts, APPTAINER_BIND, a build to its end (compute node; part srunpty from the front end)
    python test/cluster/limits.py DIR [CASE ...]   # B1: the Slurm limits with stand-ins around the real commands (compute node, 30 minutes; 'midnight' takes until 00:03 UTC)
    python test/cluster/held.py                   # what Slurm says of a held job, with and without a dependency (front end, two test jobs, two minutes)
    test/cluster/race.sh DIR [SECONDS] [EARLY]    # one winner for each claim when three processes on several hosts try at once; the ledger lock across hosts (front end, one array job of two short tasks, about five minutes; no box; also from a box with Slurm access, then with ACCOUNT= in front)
    python test/cluster/deadbroker.py DIR         # walls killed between submitting and releasing a group (compute node, 35 minutes, two held test jobs)
    python test/cluster/group.py DIR              # sbatch --group: a group that runs, three that are refused, --test-only (compute node, up to four short test jobs)
    python test/cluster/proxyjob.py DIR       # a job from a box has the proxy variables of its box (compute node, one test job, fresh DIR)
    python test/cluster/proxy.py DIR          # proxy variables and what reaches the internet, host and box
    python test/cluster/requeue.py DIR        # a job from a box is not requeued into a second run (one test job)
    python test/cluster/sharedpid.py DIR frontend|node   # no Slurm access in a box that shares the host's processes (fresh DIR)
    python test/cluster/info.py DIR [CLAUDE_HOME [IMAGE]]   # what a box is told about itself: /walls/info and the instructions file (fresh DIR)
    python test/cluster/presets.py DIR [NAME ...]   # which hosts pip, pixi, conda, git and the Claude installer ask for under the relay (fresh DIR)
    python test/cluster/sciencehosts.py DIR   # the presets literature, sequences and pathways: every host of them fetched from a box under the relay, storage and upload hosts refused (compute node, one test job, fresh DIR)
    python test/cluster/setupnet.py DIR       # setup with a limited network, Claude Code installed under the relay, the presets (fresh DIR)
    python test/cluster/foldernet.py DIR      # the network of one folder: its own hosts and kind of network, in boxes and their jobs (compute node, two test jobs, fresh DIR)
    python test/cluster/ownhome.py DIR [install]   # a box home for each folder: what a box leaves in its home is not there for another folder; a job has its box's home; with install, Claude Code into one folder's home under the relay (compute node, one test job, fresh DIR)
    python test/cluster/menukeys.py DIR [local]   # walls permissions with arrow keys through srun --pty: keys whole, at once, in pieces, with noise; a terminal that is not UTF-8; in a pane of tmux (a server of its own); the job cancelled at a question (front end, one short job per case; no box)
    python test/cluster/usual.py DIR          # prompt, window size, Ctrl-C, Ctrl-Z, TERM and HUP still work

The rules they follow are in `OPEN-ITEMS-PLAN.md`, section S. What was run
and what came of it is in `TESTED.md`.
