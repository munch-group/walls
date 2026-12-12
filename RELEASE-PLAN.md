# Plan: what is left before a release

**Done.** Released by the owner on 2026-12-12 as 0.4.2 (PyPI only) and
0.4.3 (PyPI and conda). This file is kept as the record of what was
checked before; what stays open is in `OPEN-ITEMS.md`.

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

2. **Changelog: the date.** `git log v0.3.4..HEAD` was read against the
   changelog on 2026-12-12; one line was missing (the check of
   `slurm.partitions`) and is added. Left: date the 0.4.2 section at the
   release.

3. **Published documentation: done 2026-12-12**, apart from two
   statements of the owner's on the overview page that were left as they
   are: that walls is not yet on PyPI or the conda channel, and the empty
   section "Inside the walls". The overview describes the group; the
   command line page is as the code has it; the API pages were
   regenerated; the whole site renders.

4. **The dead broker, for real: done 2026-12-12**, it holds (`TESTED.md`).

5. **One clean run of everything: done 2026-12-12** on the source files
   of `a5c41d5` (`TESTED.md`). A change to `src/` after that calls for
   `pixi run test-all` and `group.py` again.

6. **An installed copy: done 2026-12-12.** A wheel built from the tree
   holds the same files as `src/walls`; `group.py` holds with walls run
   from it.

## Steps that do not block, but belong to this release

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

## What is left

Nothing that blocks. For the owner at the release: the date of the 0.4.2
section in the changelog, step 9, and the release command itself.
