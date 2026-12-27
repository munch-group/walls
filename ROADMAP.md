# The way to 1.0

Written 2026-12-27, at version 0.5.0. No large feature is missing. What is missing is proof that things work, and a decision about what 1.0 promises. Tick a point when it is done; what a point turns up goes to `OPEN-ITEMS.md`.

## What 1.0 promises

- **Commands and settings** keep their names and their meaning until 2.0.
- **Files in `~/.walls`:** every 1.x reads what an earlier 1.x wrote.
- **The wall:** no known way out of a box except those listed on the technical page.
- **Where it works:** what was tested, such as Slurm 25.11 and x86_64. Anything else may work.

## 1. Tests and releases that can be trusted (0.5.x)

- [x] The tests run on GitHub on Python 3.9, 3.10 and 3.13, and nothing is published when one fails.
- [x] The tests of the menu run in a walls box too.
- [x] A relay started by a test is the one of the checkout.
- [x] `bump_version.py --release` makes `1.0.0` of `1.0.0.rc1`.
- [x] A release candidate is not "latest" on GitHub, and has a label of its own on conda.
- [x] The conda package is built from the tag.
- [x] `pixi run release` checks that the commit is on GitHub and passed the tests there.
- [x] Seen to work: a push with green tests, then a release made this way (0.5.1, 2026-12-27).

## 2. The last breaking changes (0.6.0)

- [ ] Remove `walls pull`, the old name of `walls fetch`.
- [ ] Move the owner's own setup to a box home for each folder. Then remove the shared home and the code that moves older setups. (To decide. The cost: a new login to Claude in each folder, and old conversations are not in the new homes.)
- [ ] Decide whether the preset `github` stays, now that there is read-only GitHub.
- [ ] Remove the `allow_*` settings nobody uses.
- [ ] A format number in the config file. An older walls stops at a setting it does not know, without saying that the file is from a newer one.
- [ ] Close the small gaps of the review of 2026-12-23 (`OPEN-ITEMS.md`), such as hexadecimal addresses on `network.allow`.
- [ ] Go through `NEW-FEATURES.md` and `notes.txt`: each point goes in now, or waits for 1.1.

After 0.6.0 only fixes go in until 1.0.

## 3. Checks on the real cluster (0.6.x)

- [ ] Run the scripts in `test/cluster` again: they have not been run since `walls run` became required.
- [ ] Try what has unit tests only: logs and artifacts of GitHub Actions; `walls fetch` from GitHub; `walls moved`, then `claude --continue`; `walls prune` deleting something; the shell function `claude`.
- [ ] A fresh security review of `relay.py`, `ghread.py`, `broker.py` and `push.py`.
- [ ] A colleague installs walls with nothing but the documentation, while someone watches.
- [ ] Sort `OPEN-ITEMS.md` into what blocks 1.0, what is a documented limit, and what is dropped.

## 4. A release candidate (1.0.0.rc1)

Two weeks of daily use. A security fix, or a command or setting that changes, means a new candidate and two new weeks. Other small fixes do not.

    pixi run bump major --pre      # 1.0.0.rc1
    pixi run bump pre              # 1.0.0.rc2, when it takes another
    pixi run bump release          # 1.0.0

## After 1.0

Git LFS, submodules inside submodules, `walls doctor --libs`, more presets, other versions of Slurm.
