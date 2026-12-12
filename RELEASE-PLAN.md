# Plan: what is left before a release

Written 2026-12-12. State of `main`: 12 commits ahead of the last
version bump (`c64022a`, 0.4.1), none pushed; 808 unit tests pass on
Python 3.9, 3.10 and 3.13. The last tag is `v0.3.4`; 0.4.0 was never
tagged. This plan lists what stands between that state and a tag, in the
order to do it. Items are removed here as they are done; what is found on
the way goes to `OPEN-ITEMS.md`.

The release itself (`pixi run release ...`, which bumps, commits, pushes
and tags) is run by the owner. Nothing in this plan pushes.

## Decisions to take first

They change what the steps below do. A recommendation is given for each.

| | Question | Recommendation |
|---|---|---|
| R1 | **Which version is this?** `pyproject.toml` says 0.4.1, the changelog's only section is "0.4.0 (not yet released)", and no `v0.4.0` tag exists. | Release as **0.4.1** and rename the changelog section to "0.4.1", with one line saying that 0.4.0 was not released. The release task bumps again, so either run it with a bump that lands on the wanted number, or set the version back to 0.4.0 first. |
| R2 | **The relay.** Built, unit-tested, real run half done, refused by a switch. | **Ship it switched off**, as it is now. Finishing it is its own piece of work (`RELAY-PLAN.md`) and does not hold up this release. |
| R3 | **Which README is published?** `README.md` (what PyPI and GitHub show) has 3 lines. All documentation of this cycle went into `_README.md` (218 lines), which nothing publishes. | Decide whether `_README.md` becomes `README.md`, or whether its content belongs in `docs/pages/`. Until then the group feature, the limits and the upgrade notes are not in anything a user of the release reads, apart from the changelog and the technical page. |
| R4 | **Deviations from `group-submission.md`.** Approved: hold, then release. Not yet approved: `--wait` and every option but `--parsable`/`--test-only` refused beside `--group`; `%N` read on the line only, not in `#SBATCH` lines; at most 32 lines and 8 MiB; a group given up when Slurm is too slow for it to be submitted within six minutes. | Accept all four. Each is a refusal with a message, and loosening one later breaks nobody. |
| R5 | **Is "walls died between submit and release" to be run for real before the release?** It needs the 30 minutes of the mark. | Yes, once (step 4). It is the one path of the group that changes the count of live jobs and has only unit tests. |

## Steps that block a release

1. **Make the unsteady relay test steady.**
   `test_a_slow_or_long_request_and_too_many_at_once` in
   `test/test_relay.py` failed in about one of three full runs. Find what
   it races on (a deadline against a thread start is the likely cause),
   make it wait for the state instead of for a time, and run the file 30
   times in a row. The code is switched off, but a red test run blocks
   the release workflow all the same.

2. **Changelog and version (after R1).**
   - Rename the section and date it.
   - Check that every user-visible change since `v0.3.4` is in it: the
     guard that ends a box when walls dies, the refusal kinds and exit
     codes, `walls-limits`, `sbatch --group`, the "Upgrading from 0.3.x"
     notes. Read `git log v0.3.4..HEAD` against it once.
   - Say nothing of the relay, or one line that the setting exists and is
     refused (after R2).

3. **Published documentation (after R3).**
   - Whatever becomes the published README must describe Slurm access as
     it now is, including the group.
   - `docs/pages/cli.qmd` and `overview.qmd`: read them for statements
     this cycle made wrong (exit codes, `walls config` keys, Slurm
     commands in a box).
   - Render the whole site once with quarto and look at the technical
     page; it was rendered alone before the last two edits, not since.

4. **The dead broker, for real (after R5).** A script in `test/cluster/`:
   a box submits a group and its walls is killed (by recorded pid) after
   the lines are submitted and before the release; this needs a hook to
   stop at that point, or a stand-in `scontrol` that blocks. Then: the
   jobs are held and counted; 30 minutes later a count from another box
   gives them up, the next submission cancels them, and the count of live
   jobs is back. Two test jobs, held, so nothing runs. Record in
   `TESTED.md`.

5. **One clean run of everything on the release commit.**
   `pixi run test-all`; then on a compute node `group.py`, `limits.py`
   (without the midnight part), `review3.py noflood`, `ending.py`,
   `images.py`; on the front end `held.py`. All were run during the
   cycle, but at different commits. Record the commit and the results in
   `TESTED.md`.

6. **An installed copy, not the source tree.** Build the package
   (`pixi run` build task or `python -m build`), install it into a fresh
   environment in the worktree, and run a box with Slurm access and one
   group from it. This catches a file that is in the tree but not in the
   package (the perl client, the wrapper, templates). The owner's
   installed walls and `~/.walls` are not touched.

## Steps that do not block, but belong to this release

7. **`walls doctor` prints FAIL for a skipped `~/.local/bin`** (open
   item). It is a warning, not a failure; a new user sees FAIL on a
   normal setup.

8. **Go through `OPEN-ITEMS.md` once** and mark what the release notes
   should name as known limits: no relay, Slurm versions other than
   25.11 untested, what cannot be run for real here. Nothing to build.

9. **Untracked files in the tree** (`feature.md`, `token-feature.md`,
   `group-submission.md`, `walls-limits-proposal.md`): the owner's;
   decide whether they are committed, ignored or left out. The plan files
   (`LIMITS-PLAN.md`, `SLURM-PLAN.md`, `OPEN-ITEMS-PLAN.md`,
   `RELAY-PLAN.md`, this file) are in the repository and are not part of
   the package.

## Not part of this release

- Finishing the relay: fix `test/cluster/relay.py`, the four checks not
  yet run, its documentation, then take the switch out.
- `walls doctor --libs` and the other items of `OPEN-ITEMS.md` that are
  not named above.

## Order and size

Decisions R1 to R5, then steps 1, 2 and 3 (an afternoon together), step 4
(an hour of work and the 30 minutes of waiting, which can run beside step
3), steps 5 and 6 last, on the commit that is to be tagged. Step 7 any
time before step 5.
