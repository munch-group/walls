# What has been run for real

Records of checks that started real boxes or submitted real jobs, newest
first. What is still untested is in `OPEN-ITEMS.md`; the scripts are in
`test/cluster/`. (The records of earlier runs are still in `OPEN-ITEMS.md`
and move here with step E2 of `OPEN-ITEMS-PLAN.md`.)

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
