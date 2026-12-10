# What has been run for real

Records of checks that started real boxes or submitted real jobs, newest
first. What is still untested is in `OPEN-ITEMS.md`; the scripts are in
`test/cluster/`. (The records of earlier runs are still in `OPEN-ITEMS.md`
and move here with step E2 of `OPEN-ITEMS-PLAN.md`.)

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
