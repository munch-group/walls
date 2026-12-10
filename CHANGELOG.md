# Changelog

## Unreleased

### Hardening (see OPEN-ITEMS-PLAN.md, part C)

- walls records every folder it walls and every read-write mount it gives (`~/.walls/walled`, listed by `walls config walled`). What lies in such a place is treated as something a box may have prepared, also by a launch in another folder: all boxes share one box home. The record is filled once from what earlier versions left (folders with settings, the Slurm ledger, push clones, scratch folders). The first check to use it is the lookup of `apptainer`; a program is also passed over when a link on the way to it lies in such a place.
- A box no longer holds the terminal walls was started from: it gets a session and a pseudo-terminal of its own, and walls copies bytes between the two. Before, a box could put characters into the terminal's input, which the shell ran after the box had ended (seen on the cluster, front end and compute node; also with output redirected, through `/dev/tty`). This holds for every box, for `walls setup`, `walls claude install` and `update`, and for `walls image pull` and `build`. Ctrl-Z now suspends the program in the box, not walls.
- The session keyring is replaced before walls first runs a program from an image (it was after the probes for glibc and perl); the probes get a session of their own and no site bind paths.
- A warning at start when a box has Slurm access and shares the host's processes.
- `apptainer.extra_args` accepts only arguments that do not add or change a mount. **A configuration with `--bind` or the like there is refused**: use `mounts.ro` and `mounts.rw`.

### Slurm access: limits a box can read

- `walls-limits`, a new command in a box, prints what may be submitted and how much is left (`key=value` lines, `format=1` first).
- A refused `sbatch` says on one line of stderr what to do: `walls: refused (later|tomorrow|never): ...` with exit codes 75, 76 and 77, or `walls: unknown: ...` (74) when walls cannot tell whether a job exists. Refusals from Slurm itself and the other commands are unchanged.
- `slurm.max_jobs` and `slurm.max_submissions_per_day` now count the jobs and submissions of the folder's own boxes. New global-only settings `slurm.user_max_jobs` and `slurm.user_max_submissions_per_day` cap all folders together; their default, `auto`, is the largest value the folder setting has anywhere in the configuration, so an existing configuration allows the same total as before.
- The daily count follows the UTC day (it followed the local date of the machine walls ran on).
- An `sbatch` that Slurm does not answer in time is settled: either the job is given up and never runs (`later`), or it had started and is reported as submitted. Before, the answer was "not known whether the job was submitted".
- After an `unknown` answer the same request is not submitted again for ten minutes.
- `sbatch --test-only` checks the counts too.
- The per-user lock is waited for at most seven minutes; the refusal names the process that holds it.
- Refusals that tell how to change a setting name the scope (`--folder DIR` or `--global`).
- `walls slurm jobs` labels the directory a job was submitted from as "SUBMITTED FROM".

### Fixed

- An oversized `--array` or `--dependency` value (also in a `#SBATCH` line) left the job's folder behind in `~/.walls/slurm/jobs` on every attempt and could fill the home folder. Option values are now limited to 4 KiB (`--wrap` and `--export`: 64 KiB), a dependency to 100 jobs, and a job folder is removed whenever Slurm did not take the job.
- A job that Slurm accepted was reported as an internal error, and its record lost, when walls could not write the record.
- A script file that could not be opened was reported with text supplied by the box.
- The Slurm commands in a box died without a message when the broker was serving as many requests as it can and the request was large.
