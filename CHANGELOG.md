# Changelog

## Unreleased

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
