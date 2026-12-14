# Plan: walls for people who do not configure it

Status: release A is built and run on a compute node (2026-12-12, `TESTED.md`); B (`walls.settings`) and C (`walls menu`, numbered prompts as the owner chose) are built and unit-tested (2026-12-12); the menu was not yet used by someone new to walls. Since 2026-12-13 the menu is moved in with the arrow keys and shows state as `(x)` and `[x]` (the owner's choice after an experiment through `srun --pty`; numbered prompts stay as `--numbers` and where there is no terminal); see "Release C". Reviewed twice (security; use and correctness), 2026-12-12. Both said: build with changes. The section "After the reviews" is what is built, in the order given there; where it differs from the text after it, it wins.

## After the reviews

The reviews moved the weight: a non-expert's first hour is decided by what `walls setup` asks, by presets with a one-line command, and by what Claude and the refusal texts tell them. A menu comes last. And the "Refused" screen as first designed would have made walls weaker than it is.

### Release A: presets, one command, setup, texts

1. **Presets hold download hosts only, each entry checked.** The relay cannot tell reading from writing, and every preset's text says so.
   - `claude`: what Anthropic lists as required (`api.anthropic.com`, `claude.ai`, `platform.claude.com`, `downloads.claude.ai`, all port 443), confirmed by a real run of the installer and the update. No telemetry and no shared storage hosts. The hosts Claude Code asks for by itself and does not need are kept in a second list, "known, not needed", so that the log can say so.
   - `python`: `pypi.org`, `files.pythonhosted.org`. Never `upload.pypi.org` (a test says so).
   - `conda`: the hosts packages are downloaded from, as a real run of `pixi` and `conda` shows them; no host that only takes uploads.
   - `github`: named for what it is: "download from GitHub, and upload to it: anything Claude can read could be sent to any GitHub account". Never part of another choice.
   - No `r` preset in this release.
   - A table of retired entries (entry, since which version, why): `walls doctor` and `walls net list` name entries of your list that a preset no longer holds.
2. **`walls net allow NAME|HOST ...`, `walls net remove ...`, `walls net list`** (`list --presets` shows the presets). `allow` shows the entries it adds and what they open before it writes. A bare host means port 443. Not accepted by these commands: an IP address, a port other than 443 (`walls config add network.allow` stays for those, and says what it opens). `remove NAME` leaves an entry that another applied preset holds. When `apptainer.network` is not `relay`, both say that the list counts for nothing yet.
3. **`walls setup` asks whenever `apptainer.network` was never set** (not: when no file exists), so that people who upgrade are asked too. With a person at a terminal:

       How much of the network may Claude use?
         1. Only its own service. It cannot install packages or read web pages.
         2. Also download Python and conda packages (PyPI, conda-forge, bioconda).   [default for a new setup]
         3. Keep it as it is: no limits (Claude reaches everything you reach).       [default when walls was set up before]

   GitHub is offered afterwards by name, default No. "No limits" is not offered to a new setup; `--network all` exists. Without a terminal or with `--yes`: a new setup gets 2, an earlier one is left as it is and told so. `--network own|packages|all`. Every start with the key unset says one line. `config.DEFAULTS` keeps `host`.
4. **The front end no longer leads to the weakest setting.** With the relay set, the refusal on a host without a private process list names `srun --pty walls` and nothing else; the relay's own refusal no longer suggests `host`. `walls setup` looks first whether a box can have its own process list here and says "run `srun --pty walls setup`" before it asks anything.
5. **Installing Claude Code under the relay.** No question when the configured list holds the `claude` preset; otherwise the missing entries are named and asked for, default No; `--with-network` stays. The installer's success is checked by looking for the program, not by the exit code of a pipe (today a refused download reports success). After a failure under the relay, what this run was refused is printed, with "this walls version's list may be old: upgrade walls, or `walls claude install --with-network`".
6. **The texts people and Claude read name the new commands**: `/walls/info/info.txt` (the presets not applied, with the one command and what each opens), the relay's refusal hint, `walls net log`, `walls doctor`, the hint after `config set apptainer.network`. Each says how to go on: leave Claude, start it again, `claude --continue`. A unit test resolves every quoted `walls ...` command in these texts and in the docs against the commands and settings that exist.
7. **`walls net log --summary`**: one line per refused target, sorted by name, with what walls knows about it: "in preset `conda` (`walls net allow conda`)", "asked for by Claude Code itself, not needed", or "not known to walls: anything Claude can read can be sent there". It never proposes a command for a host outside the presets, never shows an IP address or another port as something to allow, and marks what came from the box that installs Claude.

### Release B: the settings in one place

The table holds only label, help, group and a function `loosens(old, new) -> reason or None` (a key without one counts as loosening). Kinds come from the type of the default; the choices of a setting are one constant that the validator reads too. Feeds `walls config --help` and a docs page.

### Release C: `walls menu`

Built first as numbered prompts (0.4.8): digits and Enter through `click.prompt`, no raw terminal mode. Changed on 2026-12-13, by the owner's choice, to arrow keys with state shown in the rows: `(x)` for one of several, `[x]` for what is on, a block of `*` rows for what does something else, the right arrow into a list and the left arrow back, in colour. Standard library only (`termios` cbreak mode, `select`); cutie is not on conda-forge. An experiment and then the menu itself ran through `srun --pty` (`test/cluster/menukeys.py`, `TESTED.md`). Numbered prompts are kept for `--numbers`, no terminal, `TERM=dumb` and a terminal of fewer than 12 lines.

What stays true of the earlier objection: a box in the background of the same terminal can print over the menu, and the terminal's answers to queries it prints arrive as input. Escape sequences that are no arrow key are dropped whole, and every change that weakens the wall takes the word `yes` typed in the terminal's ordinary mode, so what such input can do is move the cursor or take a tick away.

Also by the owner's choice (2026-12-13): hosts a box was refused are rows of the list of hosts, without a tick, in place of a summary to read and a name to type. This puts a name a box chose in front of the owner as something to tick, which the first reviews advised against. What is kept: only names `walls net allow` takes, sorted by name, at most 15, a warning above them, and the command, the host and the typed `yes` before it is written. `walls net log --summary` still names a command for presets only.

By the owner's choice (2026-12-14): allowing a host or a preset with the arrow keys is asked on the menu's own screen, with a text on what it risks (one per preset in `presets.Preset.danger`, a general one in `presets.UNKNOWN_DANGER`) and two rows to choose from between lines of `=`, in place of the typed `yes`. This gives up the typed word for the change a box has most reason to want. What is kept in its place: the cursor starts on No; keys that wait when the question is shown and those of its first half second are dropped (`POPUP_WAIT`); a lost arrow leaves the cursor on No. What no longer holds: input that reaches the terminal as keys (Down or Up, then Enter, more than half a second after the question) allows the host. `--numbers` keeps the typed `yes`.

By the owner's choice (2026-12-14): every question before a weakening change is of that kind (`menu.apply`, `menu._asked`), and the menu changes the current folder only. `menu.scope` and its question are gone; every command the menu runs is without `--global`; what is set for all folders is shown and its row names the command (`menu._elsewhere`); settings in `config.GLOBAL_ONLY_KEYS` are shown with their command. For this `apptainer.network` and `network.allow` left `GLOBAL_ONLY_KEYS` (see `OPEN-ITEMS-PLAN.md`, step C22), and `walls net allow|remove` take `--global` and `--folder` with the current folder as the default. After two adversarial reviews (2026-12-14, one of the navigation on a pseudo-terminal, one of what the menu holds): the menu holds the settings with `menu=True` in `settings.SETTINGS` only (network, folders, `path.mount_host_path`, Slurm on and its limits per folder, `shell.env_pass`); "All settings" and every row that named a command are gone, and a row that is set for all folders or built in cannot be chosen (`menu._elsewhere` is gone again). The folder is recorded as walled at the first change the menu makes (`menu.run`, `menu._record_here`), not at its start (the owner, 2026-12-14, after the review). The screens have no colour of their own any more (the owner, same day): bold for the cursor's row, dim for rows that cannot be chosen. Not taken from the reviews: asking again after a typed value is refused; paging long output of "Show what a box started here is allowed". The menu refuses a folder no box is started in at its start (`menu._no_box_here`), with the checks a box start makes of the folder.

- First level: Network, Folders, Slurm jobs, What a box here is allowed now, What was refused, Check (doctor), Claude (installed, logged in), Quit. Scope is asked at a change that has one; from a folder that is not walled it is "all folders".
- A change that loosens is confirmed by typing a word, after pending input is discarded. Enter alone never writes one.
- "What was refused" is the summary of A.7: read-only for everything outside the presets. A preset is offered by its own name and text.
- Not editable in the menu, shown with their command: `install.allow_writable`, `launch.allow_shared_keyring`, `slurm.allow_shared_pid`, `push.allow_old_git`, `apptainer.extra_args`, `apptainer.binary`, `apptainer.private_pid`, `paths.*`, `path.parents`, `shell.env_pass`, `slurm.bin_dir`, `image.source`.
- The menu and `walls net allow|remove` run the same installation check as a box start and show the configuration's path when it is not `~/.walls`.
- Values from a box are shown with `info.quoted`, never cut.

### Not taken over, or left

- An `r` preset; Hugging Face, NCBI and other data sites (ftp and rsync cannot go through the relay: the docs say to download on the host and mount read-only).
- Limits of the cluster shown in the Slurm screen.
- Setting `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` in a box: to look at with the owner; the "known, not needed" list covers the log meanwhile.


## Aim

Someone without background knowledge should be able to run Claude Code in walls safely: install, `walls setup`, start. What they get without deciding anything must be the safe choice, and what they may want to change must be reachable without knowing the names of settings.

Decided by the owner (2026-12-12): a new setup gets `apptainer.network = relay`; a menu command is wanted; it should not fall behind the commands and settings.

## Where the defaults stand

Safe today: Slurm access off, own process list, no aliases imported, nothing mounted but the folder, the box home and the host `PATH` read-only, the instructions file on. Not safe: `apptainer.network = host`: a box has the user's whole network, including services on `localhost`.

## Step 1: one table of settings

A new module `walls.settings` with one entry per key of `config.DEFAULTS`:

- `label`: a few words a non-expert reads ("Which hosts Claude can reach").
- `help`: one or two sentences: what it does, and what a larger value gives away.
- `kind`: bool, choice (with the choices and a label for each), number, duration, size, list of folders, list of `host:port`, text.
- `scope`: global only, or folder and global (from `config.GLOBAL_ONLY_KEYS`, not repeated by hand).
- `loosens`: which values make the wall weaker (for a warning line and a confirmation).
- `group`: files, network, Slurm, shell, advanced.
- `advanced`: not shown in the menu's first level (`apptainer.binary`, `slurm.bin_dir`, `launch.allow_shared_keyring`, ...).

Used by: `walls config --help` (the list that is written by hand today), a generated docs page of settings, the menu. A unit test fails when a key of `DEFAULTS` has no entry, an entry has no key, or a choice is not accepted by `config.validate_table`. No behaviour changes in this step.

## Step 2: the relay for new setups, with presets

### Presets

Named lists of `host:port`, constants of the walls version, in `walls.presets`:

- `claude`: what Claude Code needs to run, log in and update itself.
- `python`: PyPI (`pip`, `uv`).
- `conda`: conda-forge and bioconda through anaconda.org and prefix.dev (`conda`, `mamba`, `pixi`).
- `github`: clone, fetch and push over https, release downloads, raw files.
- `r`: CRAN and Bioconductor.

The entries are found by running the tools in a box under the relay and reading `walls net log` (a real run on a compute node per preset, repeated until the tool works; recorded in `TESTED.md`). A preset that is not verified this way is not shipped. Hosts that take uploads from anyone are named as such in the preset's help (GitHub: a box can push what it reads to any repository it has a token for, and without a token it can still send data in requests).

Applying a preset writes its entries into `network.allow`, one by one, so that `walls config get network.allow` and `/walls/info/info.txt` show hosts and nothing hidden. A preset is not a setting of its own: nothing is allowed that the list does not show. When a later walls version changes a preset, lists already written do not change; `walls doctor` says "the preset `conda` has entries your list lacks" and names the command.

New commands, thin over `config`:

    walls net allow NAME|HOST:PORT ...     # add a preset or entries (global)
    walls net deny NAME|HOST:PORT ...      # remove
    walls net list                         # the list, grouped by preset, with what is extra
    walls net presets                      # the presets and their entries

### `walls setup`

When `walls setup` creates the configuration (no `config.toml` before), it writes `apptainer.network = "relay"` and the `claude` preset. Interactive, it asks one question first:

    What may Claude reach on the network?
      1. Only Anthropic (Claude itself). Installing packages will not work until you allow more.  [default]
      2. Anthropic, and package sites: PyPI, conda, GitHub.
      3. Everything this machine reaches (no network limits).

With `--yes` it takes 1, or `--network anthropic|packages|all`. An existing configuration is not changed; `walls doctor` then says in its network line that `walls menu` (or `walls net allow`) can limit it. `config.DEFAULTS` keeps `host`: changing it would change every existing installation that never set the key.

Installing and updating Claude Code (`walls setup`, `walls claude install|update`) runs in a box under the relay with the `claude` preset's list, whatever the configured list is, when the setting is `relay`. With `none` it is refused as today.

The relay is refused in a box that shares the host's processes (a cluster front end with `--no-private-pid`). For a new user who starts walls on the front end that refusal is the first thing they see: its text gets a plain first sentence ("Start walls on a compute node: `srun --pty walls`").

## Step 3: `walls menu`

A full-screen-free menu in the terminal: a title, a few lines of text, a list to choose from with the arrow keys or a digit, `q` or Esc to go back. No dependency: about 150 lines over `termios` (walls has its own terminal handling already), and numbered prompts through `click.prompt` when stdin or stdout is not a terminal or `TERM` is `dumb`. cutie was looked at and not taken: a further package on PyPI and conda for a hundred lines, in a program that runs outside the box.

First level, by what the user wants:

    walls: what Claude can do in a box          (settings for all folders | this folder)

      Network       Only Anthropic                         >
      Folders       this folder; 0 more read-write, 1 read-only   >
      Slurm jobs    off                                    >
      Refused       3 hosts and 1 job were refused today   >
      Check         run 'walls doctor'
      All settings                                          >
      Quit

- **Network**: the three choices of setup; presets as on/off lines; "another host" (typed as `host` or `host:port`, port 443 assumed and shown); the entries with "remove".
- **Folders**: add a folder read-only or read-write (typed, with completion left out; the rules of `walls --rw` apply and their refusals are shown), for this folder or all.
- **Slurm jobs**: on/off; then the limits as labelled lines (most jobs at once, longest time, most memory, CPUs) with the current value and the cluster's own limit where known.
- **Refused**: from `walls net log` and `walls slurm log --refused`: one line per target or reason, with how often and from which folder; choosing one shows what allowing it means and the exact change, default answer No.
- **All settings**: generated from the table of step 1, by group; each setting with label, help, current value, where it is set (default, global, folder), and an editor by kind. Advanced ones behind a last line.

Rules:

- Every change goes through the same functions as `walls config`, `walls net` and `walls slurm` (validation, scope rules, the hint after `apptainer.network`). The menu holds no rule of its own.
- Before a change is written the menu shows the command that does the same, and writes only after Enter. So the menu teaches the commands and a change can be repeated in a script.
- A change that loosens the wall (from the table) is shown with one line saying what it gives away, and the default answer is No.
- After a change: "counts for boxes started after this".
- Text that came from a box (host names in the log, folder names, job names) is printed through `printable` and never as part of a question's wording.
- In a box (`WALLS_BOX` set) `walls menu` says that settings are changed outside the box, and ends.

What is generated and what is written by hand: the settings screens come from the table; the first level and the task screens (network, folders, Slurm, refused) are written by hand, each a short function over the same table. A test walks every screen with scripted keys.

## Step 4: suggestions from the logs

Part of "Refused" above, built last. The same list without the menu: `walls net log --summary`.

## Not in this plan

- A default-deny for existing installations.
- Wildcards in `network.allow`.
- A graphical or web interface.

## Tests

Unit: the table against `DEFAULTS` and the validator; presets parse as list entries; `net allow|deny|list`; setup writes relay and the preset only into a new configuration, each `--network` value, `--yes`; the install box's list; every menu screen with scripted input, on a pseudo-terminal and as numbered prompts; a loosening change needs a yes; text from a log with escape sequences; the menu in a box.

Real (compute node, test `WALLS_HOME`): per preset, the tool it is for works under the relay with only that preset and `claude` (pip install, pixi add, conda install, git clone over https, R install.packages), and `walls net log` is empty afterwards; `walls setup` from nothing under the relay installs Claude Code; the menu through a pseudo-terminal: allow a refused host, start a box, the host is reached.

The owner's to try: logging in to Claude in a box of a new setup (the hosts a login needs are in the `claude` preset only after that was seen to work), and the menu by someone who has not used walls.

## Questions for review

1. Is writing the relay only into a new configuration the right line? What does a user see who upgrades, and one who has no configuration but old folders?
2. Are presets a new way to allow more than the user understood? Is "GitHub" too much for one line (it is a place to send data to)?
3. The "Refused" screen turns names chosen in a box into a one-key approval on the host. Is "default No, shows the change, says every folder" enough?
4. Is a menu without a library right, and what does the fallback need so that it works over a slow ssh line, in tmux, and in a terminal that sends other escape sequences?
5. Is the first level right for a non-expert? What is missing, what is too much?
6. Installing Claude Code under the relay with a fixed list: what does that open, and what happens when Anthropic moves a download host?
7. Does anything here weaken what walls promises today?
