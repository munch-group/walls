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

- [x] Remove `walls pull`, the old name of `walls fetch`.
- [x] Remove the shared box home and the code that moves older setups.
- [x] Remove the preset `github`, now that there is read-only GitHub.
- [x] Remove the `allow_*` settings nobody uses. `install.allow_writable` stays, for developing walls.
- [x] A format number in the config file, and an older walls says that the file may be from a newer one.
- [x] Close the small gaps of the review of 2026-12-23: hexadecimal addresses on `network.allow`, and tokens passed in with `--with-network`.
- [x] Go through `NEW-FEATURES.md` and `notes.txt`: all of it is in.

After 0.6.0 only fixes go in until 1.0, but for small conveniences: `walls fetch --complete` and `walls claude prepare` in 0.7.0, and a `walls setup` that asks nothing and runs on a front end in 0.8.0.

## 3. Checks on the real cluster (0.6.x)

- [x] Run the scripts in `test/cluster` again: they have not been run since `walls run` became required. (Done 2026-12-29: `ownhome.py`, `sharedpid.py`, `setupnet.py`, `images.py`, and the others with `all.sh`, but for five that look at the cluster and not at walls.)
- [x] Try what has unit tests only: logs and artifacts of GitHub Actions; `walls fetch` from GitHub; `walls moved`, then `claude --continue`; `walls prune` deleting something; the shell function `claude`. (Done 2026-12-30.)
- [x] A fresh security review of `relay.py`, `ghread.py`, `broker.py` and `push.py`. (Done 2026-12-30: three findings fixed, two left in `OPEN-ITEMS.md`.)
- [ ] A colleague installs walls with nothing but the documentation, while someone watches.
- [x] `walls doctor` has a better name, `walls check`, and output that is easier to read.
- [ ] Sort `OPEN-ITEMS.md` into what blocks 1.0, what is a documented limit, and what is dropped.

## 4. A release candidate (1.0.0.rc1)

Two weeks of daily use. A security fix, or a command or setting that changes, means a new candidate and two new weeks. Other small fixes do not.

    pixi run bump major --pre      # 1.0.0.rc1
    pixi run bump pre              # 1.0.0.rc2, when it takes another
    pixi run bump release          # 1.0.0

## After 1.0

- **A command for the read-only token**, such as `walls github token`: says which permissions to choose on GitHub, takes the token without showing it, saves it in a file only the user can read, checks it with GitHub and sets `github.token_file`. Once it is that easy, the login that `claude` offers in a new clone could recommend the token. Today the steps are in the documentation ("Safer: a read-only token").
- Git LFS, submodules inside submodules, `walls check --libs`, more presets, other versions of Slurm.
