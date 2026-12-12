# Plan: what is left before a release

Written 2026-12-12. State of `main`: the work since the last version
bump (`c64022a`, 0.4.1) is committed and not pushed; 808 unit tests pass on
Python 3.9, 3.10 and 3.13. The last tag is `v0.3.4`; 0.4.0 was never
tagged. This plan lists what stands between that state and a tag, in the
order to do it. Items are removed here as they are done; what is found on
the way goes to `OPEN-ITEMS.md`.

The release itself (`pixi run release ...`, which bumps, commits, pushes
and tags) is run by the owner. Nothing in this plan pushes.

## Decisions

Taken by the owner on 2026-12-12, except R4.

| | Question | Decision |
|---|---|---|
| R1 | Which version is this? | **0.4.2.** 0.4.1 was released by the owner (the version bump `c64022a`); there was no 0.4.0. `pyproject.toml` stays at 0.4.1 until the release task bumps it. |
| R2 | The relay. | **Shipped switched off** (`WALLS_UNFINISHED_RELAY`), not named in the changelog. |
| R3 | Which README is published? | **`README.md` as it is**, with a link to the documentation at <https://munch-group.org/walls> (added). `_README.md` is not published. |
| R4 | Deviations from `group-submission.md`: only `--parsable` and `--test-only` beside `--group`, and no `--wait` on a line; `%N` read on the line only; at most 32 lines and 8 MiB; a group given up when Slurm is too slow. | **Open.** |
| R5 | "walls died between submit and release" for real before the release? | **Yes** (step 4). |

## Steps that block a release

2. **Changelog: one check left.** The sections are in place ("0.4.2 (not
   yet released)" with the group and the technical page; "0.4.1" for what
   went out). Left: read `git log v0.3.4..HEAD` against the changelog
   once, and date the 0.4.2 section at the release.

3. **Published documentation.**
   - The documentation site is what a user reads (R3). It must describe
     Slurm access as it now is, including the group: today only the
     technical page does. Read `docs/pages/cli.qmd` and `overview.qmd`
     for what is missing and for statements this cycle made wrong (exit
     codes, `walls config` keys, Slurm commands in a box), and move what
     is needed over from `_README.md`.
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
   `group-submission.md`): the owner's;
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

Step 3 (a few hours), step 4 beside it (an hour of work and the 30
minutes of waiting), steps 5 and 6 last, on the commit that is to be
tagged. Step 7 any time before step 5. Done so far: the unsteady relay
test (it no longer depends on timing or on a name lookup; 40 runs in a
row pass), the README link, the changelog sections.
