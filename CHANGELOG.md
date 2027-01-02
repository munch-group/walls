# Changelog

Written by hand: add the notes of a change here with the change.

## Unreleased

- **Documentation:** how to let boxes read GitHub with a read-only token in place of the `gh` login, and why that is safer.

## 0.8.3 (2027-01-01)

- **Fixed: a box lost GitHub after some hours** ("HTTP 401: Bad credentials"). A login made with a recent `gh`, such as the one walls 0.8.2 brings, expires after a while and is replaced by `gh`. walls read it once, when the box started. It now reads it anew while the box runs, and `gh` can replace it on a compute node too, through the site's proxy.
- **Fixed: `walls fetch --complete` on a cluster front end failed in its Slurm job** with "the only container runtime on PATH is ... in a folder a box can write to".

## 0.8.2 (2027-01-01)

- **Fixed: a yes to reading a repository on GitHub could stop `claude` from starting**, when `gh` had no login. walls now looks for the login first, and offers to log in.
- **The conda package brings `git` and `gh`.** walls uses them for `walls push`, `walls fetch` and reading GitHub, and a box that reads GitHub has `gh`. They do not take the place of your own. With pip, the ones on your `PATH` are used as before.
- **walls no longer asks for your GitHub user name**: it asks GitHub whose login `gh` has.
- **The questions in a clone no longer say that a box could write the folder before.** Enter still means no then, but for GitHub not when `walls push` is set up with the same address.
- **`walls setup --alias` ends with "Open a new terminal for this to take effect."**
- **`walls check` on a cluster front end warns that boxes cannot start there**, and no longer fails. It names the command that checks a compute node.

## 0.8.1 (2026-12-31)

- **The questions of `claude` in a new clone say less, and show that they work.** Setting up `walls push` fetches the repository, which can take a while for a large one: a line "Fetching the repository..." grows a dot every two seconds until it is done. What was said after each yes is gone.
- **Fixed: `claude` in a new terminal said `walls: command not found`** when walls is installed in a conda or virtual environment that is not active there. The function now falls back to the `walls` that ran the setup. To get this, run `walls setup --alias`, which writes the function anew with the standard time, memory and account.
- **`walls setup` refuses in a project that walls itself is installed in**, and says how to install it. No box could be started there. The documentation told pixi users to install it that way (`pixi add walls`); it now says `pixi global install`.
- **Documentation:** where to report a problem, and that each folder has a box home of its own.

## 0.8.0 (2026-12-31)

- **The two questions of `claude` in a new clone are one line each.** Enter now means yes for reading the repository on GitHub too, unless a box had the folder before. What a yes gives a box is in the documentation: `gh` in the box can then read everything your login can.
- **Changed behaviour: `walls setup` runs on a cluster front end and asks nothing.** It makes a new setup with the safe choices: a network limited to Claude's service and packages, the default image, and the shell functions `claude` and `git` in `~/.bashrc`. The options `--network`, `--no-alias` and `--no-git-guard` choose otherwise. An alias of your own and lines you changed are left alone, and setup says so when a login does not read `~/.bashrc`. `--yes`, `--private-pid` and `--no-claude` are gone, as there is nothing left for them to do. It prints a line for each thing it did, and what the image download prints only when it fails.
- **New: `walls setup` adds the function `claude` for zsh too**, to `~/.zshrc`. The function `git` is still for bash only.
- **Fixed: `walls setup` did not know bash where the login shell is a program of the site's** that starts it, such as `bash-login-check`. It now looks at the shell it was typed in.

## 0.7.0 (2026-12-30)

- **Security: `walls push` could be led into another repository of yours.** A box can write `.git` in its folder, and the check that nothing in it leads out of the folder missed some ways: links deeper in `.git/objects` and `.git/refs`, a link in place of `.git/reftable`, an `alternates` file that leads to a second one, and a `refStorage` setting with an address. `walls push` would then have offered commits of the other repository, in the list it shows before it asks. All of these are refused now, for submodules and for `walls fetch` too.
- **Read-only GitHub: pages of a repository that can hold secrets are refused** (webhooks and secret scanning), and the token to clone with that GitHub puts into some answers does not reach the box.
- **Slurm in a box goes on after the machine ran out of file descriptors for a moment.** Until now the box had no Slurm access from then on.
- **New: `walls fetch --complete`.** It also runs the git commands that `walls fetch` prints, in a box of the folder without network. The branch is merged if it is the one checked out; otherwise the commits are only brought in as `origin/BRANCH`. On a cluster front end the box runs in a short Slurm job.
- **New: the shell function `claude` asks two questions in a new clone.** Whether to set up `walls push` and `walls fetch` with the address it was cloned from, and, for a repository on GitHub, whether boxes of the folder may read it there with your login. Each is asked once for a folder; `walls claude prepare` asks again. To get this, run `walls setup --alias`, which writes the function anew with the standard time, memory and account.
- **`walls check` warns when Claude Code is not installed for a folder, and no longer fails.** A box starts without it, and the first start of `claude` in the folder offers to install it. The command's help says what the exit code is: 1 when a check says FAIL, otherwise 0.
- **`walls home list` answers at once.** It no longer shows how large each box home is, which took a question to the file server for every file in it. `walls home list --size` still does. The folders stand in a column of their own, one that is gone is marked "(folder missing)", and the lines below the list say what to do about it.

## 0.6.2 (2026-12-29)

- **Changed behaviour: `walls doctor` is called `walls check` now.** The old name is gone.
- **`walls check` is easier to read.** On a terminal the checks stand under headings, `ok`, `warn` and `FAIL` have colours (not with `NO_COLOR`), long lines are folded to the terminal's width, and hosts and commands to copy have a line each. The last line counts the outcomes. In a pipe or a file each check is still one line, without colours.

## 0.6.1 (2026-12-29)

- **Fixed: with a limited network and no image, a box was refused for the wrong reason.** It said that the image has no perl. Now it says that the image is not there, and how to get it.
- **`walls doctor` no longer fails a folder whose box home is not made yet.** It said to run `walls setup`, which does not make it: the first box started in the folder does.
- When `walls setup` cannot pull the image, it says that a second try may work.

## 0.6.0 (2026-12-28)

- **What to do before you upgrade:** `walls config unset paths.own_home --global`. walls stops at a setting it does not know and names it; you can also take the line out of `~/.walls/config.toml` afterwards.
- **Changed behaviour: every folder has a box home of its own.** The one home that all boxes could share is gone, with the settings `paths.own_home` and `paths.home` and the options `--own-home` and `--shared-home` of `walls setup`. What is in `~/.walls/home` stays there and is not used. `walls setup` no longer installs Claude Code: that is done in each folder, at the first start of `claude` there or with `walls claude install`.
- **Changed behaviour: `walls setup` no longer moves the files of walls 0.3 and earlier** (`~/claude-home`, `~/claude-work`, `~/.config/walls`).
- **Changed behaviour: three settings that switched off a check are gone.** `slurm.allow_shared_pid`, `launch.allow_shared_keyring` and `push.allow_old_git`. What they allowed is refused.
- **Changed behaviour: `github` is no preset any more.** To read from GitHub: `walls config set github.read public`. To publish: `walls push`. The hosts can still be allowed by name (`walls net allow github.com`), after a question.
- **Changed behaviour: `walls pull` is gone.** It was the old name of `walls fetch` and did the same.
- **`walls push` points out files that git hooks come from.** `.githooks`, `.husky`, `lefthook.yml` and the like are named with the other files that something acts on by itself. The list is in yellow and starts with "Look at these first".
- **A configuration file from a newer walls is named as one.** The file can carry a format number, and walls says "Upgrade walls" at one it does not read. At a setting it does not know it says that a newer walls may have written it. No number is written yet, so 0.5 can still read the file.
- **Fixed: an IPv4 address in hexadecimal could be put on `network.allow` as if it were a name** (`0x7f000001:443`), with `walls config add` or in the file. It is refused now, also when a box asks the relay for one.
- **Fixed: `walls claude install --with-network` and `walls claude update --with-network` could hand a GitHub token to the box.** With `github.read` on, variables such as `GH_TOKEN` on `shell.env_pass` keep a box from starting. These two commands started theirs and passed them in; now they leave them out.

## 0.5.1 (2026-12-27)

- **New: `walls push` pushes tags.** `walls push --tag v1.0` pushes a tag whose commit is on the remote, and `walls push main --tag v1.0` a branch and then a tag on it. walls shows the tag's commit, its message and the workflow files a new tag can start, and asks. A tag the remote has already is never moved.
- **Fixed: `walls /DIR` printed the help and ended without an error on Python 3.9.** With click 8.1 a word that starts with `/` was not refused as an unknown command.
- **The relay always runs the walls that started it.** Started from a source checkout beside an installed walls, it ran the installed one. An installed walls was not affected.
- In `walls permissions`, "Show what was refused" and "Show what a box started here is allowed" start with one empty line, as the other screens do.
- **Releases are tested first.** The tests run on GitHub for every push, on Python 3.9, 3.10 and 3.13, and no package is published when one fails. The conda package is built from the tag of its version. `pixi run release` refuses a commit that is not on GitHub's `main`.

## 0.5.0 (2026-12-27)

- **Changed behaviour: only `walls run` starts a box.** `walls` alone prints the help. Before, `walls`, `walls -- claude`, `walls --ro DIR` and `walls DIR` were all taken as `walls run ...`; write `walls run`, `walls run -- claude` and `walls run --ro DIR`. **What to do once:** the function `claude` that `walls setup` put into `~/.bashrc` uses the old form and fails until it is written anew: `walls setup --alias`, then open a new shell. Add `run` in scripts of your own too.
- **Changed behaviour: folders are mounted with `--ro` and `--rw` only.** `walls run DIR` mounted DIR read-only without saying so, and is refused now.
- **The lists of commands in the help are no longer cut short.** The first line of every command fits on 80 columns.
- **What a box is told about itself is easier to read.** `/walls/info/info.txt` has shorter paragraphs, lists and empty lines between them; it says the same as before. "Show what a box started here is allowed" in `walls permissions` folds it to the width of the terminal and shows headings, commands and the entries of lists in colour.
- **`walls permissions`: what a change lets a box do is a list with bullets**, in the questions before a change that weakens the wall and before GitHub comes into force.
- **`walls permissions`: "Show what was refused" is easier to read.** Hosts stand in groups by what walls knows about them, with what to do in the menu above them. Slurm requests are shown with the latest first, each with its reason, and at most 30. What `walls net log` and `walls slurm log` print is as before.

## 0.4.30 (2026-12-26)

- **Boxes can download the artifacts of GitHub Actions.** `gh run download` failed as the logs did before 0.4.29: GitHub redirects to a storage host a box does not reach. The relay now follows that redirect too, with `github.read = own` or `list`. Nothing needs to be added to `network.allow`.
- **`gh` sends no usage reports from a box that reads GitHub.** Newer versions of `gh` send them to `cafe.github.com`, which then showed up among the hosts boxes asked for. walls sets `GH_TELEMETRY=false` in the box, and `walls net log --summary` says that the host is not needed.

## 0.4.29 (2026-12-26)

- **Boxes can read the logs of GitHub Actions.** With `github.read = own` or `list`, `gh run view RUN --log` and `gh api repos/OWNER/REPO/actions/jobs/ID/logs` failed: GitHub redirects to a storage host (`productionresultssa13.blob.core.windows.net`, `results-receiver.actions.githubusercontent.com`) that a box does not reach. The relay now follows that redirect itself and hands the box the log. The storage host gets neither your token nor anything the box sent, and nothing needs to be added to `network.allow`. A fine-grained token needs read access to Actions.

## 0.4.28 (2026-12-24)

- **The changes listed under 0.4.27 came out with this version.** The tag `v0.4.27` holds the code of 0.4.26, and there is no 0.4.27 on PyPI. Nothing else changed.

## 0.4.27 (2026-12-24)

- **The shell function `claude` takes options for `srun`.** What stands before a `--` goes to the job: `claude --mem 32G -c 4 -- --continue`. Without such options it works as before. A function that is in your `~/.bashrc` already is left as it is; `walls setup` at a terminal offers the new one and asks for time, memory and account.
- **Fixed: a box could be let to see the GitHub login when `hosts.yml` is a link.** With `github.read = own` or `list` a box does not start when it would see `gh`'s folder. Where the file `hosts.yml` in that folder was itself a link, as some tools for dotfiles make it, the place it leads to was not looked at, and a box that was given that place could read the token (since 0.4.24). It is refused now, as is a box that could write `hosts.yml`, `config.yml` or a link on the way to them or to `gh`. To see whether it concerned you: `readlink -f ~/.config/gh/hosts.yml`. If a box was given the place this names, log in anew (`gh auth logout`, `gh auth login`) and revoke the old login on GitHub, under Settings, Applications.
- **Fixed: `walls push` and `walls fetch` could be made to run a program on the host.** Git reads your global settings, and these can name programs. Where a box could write a file that `~/.gitconfig` includes, a program it named there was run. 0.4.26 had only switched off the trace files. walls now follows every include, whatever its condition, and does not run git when a box can write one of the files or a program or hooks folder they name. The refusal names the file and what to do; `walls doctor` names it too. `walls moved` and `walls prune` ask git about push clones and are refused in the same way. Setups where all of this lies outside what boxes can write are not affected.

## 0.4.26 (2026-12-23)

- **New: commits in a box carry your name and email.** `git commit` stopped with "Author identity unknown" until a name was set in the project. walls now reads `user.name` and `user.email` from your git settings when a box starts and hands over these two, nothing else of `~/.gitconfig`. A name set in the project comes first. It is on by default: commits Claude makes carry your name with nothing that marks them as Claude's, and Claude can see your name and email. `walls config set git.identity false --global` turns it off. With `includeIf` in your git settings nothing is handed over. `walls doctor` says what commits are made as. It also names `GIT_AUTHOR_*` and `GIT_COMMITTER_*` on `shell.env_pass`, which come before every other name: take them off if you used them until now. Before going back to an older walls, unset `git.identity` if you set it: an older walls refuses the settings file with it.
- **Fixed: `walls push` and `walls fetch` could be made to write to a file of yours on the host.** Git appends to the files that `trace2.*` names in your global git settings. Where a box could write `~/.gitconfig` or a file it includes, it could name any file there. walls now switches these traces off for every git it runs. Setups where no box can write those files were not affected.

## 0.4.25 (2026-12-23)

- **The refusal of a GitHub repository outside `github.read`'s scope says what to change.** It names the settings that would allow the repository, and with `own` that an organization's repositories are not covered. The help texts, the box's `info.txt` and the docs say so too.
- **`gh api` shows why walls refused a request.** Refusals on `api.github.com` are now JSON with a `message`, as GitHub's own errors are. With `--jq`, `gh` said only `invalid character 'w' looking for beginning of value`.
- **A private repository outside the scope, with `github.public` on, says why it cannot be read.** It is asked for without the login, and git said only `could not read Username for 'https://github.com': terminal prompts disabled`. A login that GitHub no longer accepts is named too.
- **`walls net log --summary` no longer offers the `github` preset while `github.read` is on.** With it on the list a box does not start. The summary also says when read-only GitHub refused requests, which `walls net log` shows with path and reason.
- **Fixed: `walls claude install --with-network` and `walls claude update --with-network` were refused with `github.read` on.** Read-only GitHub works through the relay only, so it is now left out of that one box.
- **New: `github.read = public`, read-only GitHub without a login.** Boxes can `git clone`, `fetch` and `pull` any public repository, download its raw files, releases and archives, and read `/repos/...` with `gh api`. No GitHub account, `gh` or token is needed or looked at. Most other `gh` commands need a login and are refused with a reason. Without a login GitHub answers about 60 API requests an hour for everyone behind the same address. It counts with `apptainer.network = relay` only; with another network the box starts without it. Going back to an older walls: set `github.read` to something else first, because 0.4.24 refuses the settings file with `public` in it.
- **Read-only GitHub covers raw files and release assets.** With `github.read` on, the relay now also reads and filters what goes to `raw.githubusercontent.com` and `release-assets.githubusercontent.com`. Neither needs to be on `network.allow` any more, and one that is there is filtered all the same: raw files come from the repositories in the scope only, and from other public ones with `github.public` on, and a release asset only from the address GitHub has just redirected the box to. `github.com/OWNER/REPO/raw/...` and `.../releases/latest/download/...`, which many install scripts use, work too, and a broken-off download can be resumed. For a private repository in the scope, `github.com/OWNER/REPO/raw/...` is answered from `raw.githubusercontent.com`, because GitHub takes no login at the first address.
- **`walls config set github.read` says what boxes can read from then on.** With `github.read` on, a box is refused at the start when `/usr/bin/openssl` or the host's CA certificates are missing.
- **New: GitHub in `walls permissions`.** A screen of its own turns read-only GitHub on or off for the folder: public repositories without a login, the repositories under your own account, or those on a list, which can be edited there. It says what boxes can read from then on, and asks first. What would keep a box from starting is named with the screen it is changed on, and such a choice cannot be made. A change on another screen that brings GitHub into force asks as well.
- **With `github.read` on, a command after which boxes would not start is refused**, such as `walls net allow github` or `walls config set apptainer.network host` with `own` or `list`. With `--global`, folders whose own settings are in the way are named.
- **The preset `github` is no longer offered.** With it a box can upload anything it reads. It is shown only while one of its hosts is on the list, and `walls net allow github` still works. `walls setup` no longer asks about it and says how to turn on read-only GitHub; so do `walls net log --summary` and a box's `info.txt`. `walls doctor` says when it is on. Nobody's settings are changed.
- **`walls config set KEY --empty` sets a list to no entries**, for a folder that should read none of the repositories listed for all folders.
- **New preset `connectors`, for the connectors you turned on at claude.ai.** `walls net allow connectors` lets boxes reach `mcp-proxy.anthropic.com`. It is off unless you ask for it, and asks first: some connectors can send mail and change files as you.
- **The preset `claude` also holds `code.claude.com`, Claude Code's manual.** A list written earlier does not have it and is not reported as lacking something; `walls net allow claude` adds it. `walls net log --summary` says that Claude Code's usage reports to Datadog are not needed.

## 0.4.24 (2026-12-22)

- **New: read-only GitHub for boxes (`github.read`).** With `apptainer.network = relay`, `walls config set github.read own` (your own account's repositories) or `list` (those in `github.repos`, `owner/name` or `owner/*`) lets a box `git clone`, `fetch` and `pull`, read with `gh` (repositories, pull requests, issues, `gh api` with GET) and download releases and archives, with the `gh` login of the host, while every write to GitHub is refused. The relay ends the TLS of `github.com`, `api.github.com` and `codeload.github.com` itself, with a CA made for each box and limited to those names, reads one request per connection, checks it, and sends its own copy onward with the token added; the box never holds the token. `github.login` names the account the login must belong to; a box does not start otherwise, and the first start says which login it found. `github.token_file` takes a token in place of `gh`'s login (best a fine-grained one that can only read). `github.public` lets boxes read other people's public repositories without a login. GraphQL, which most of `gh` uses, is checked for writes only and reads whatever the login can. While it is on, a box does not start with a GitHub host or an IP address on `network.allow` (the `github` preset included), with a mount that shows the `gh` login, or with `shell.env_pass` naming `GH_*`, `GITHUB_*`, `GIT_CONFIG*` or a CA variable. SSH remotes of GitHub are fetched over https in such a box. The relay process can no longer be read through `/proc` or leave a core file. Going back to an older walls: remove the `[github]` table from `~/.walls/config.toml` first, because an older walls refuses the whole file with it.

## 0.4.23 (2026-12-21)

- **New: `walls prune` deletes what walls keeps for folders that no longer exist.** For every walled folder that is gone it lists the box home, the scratch folder, the push clone, the settings and the entry on the record of walled folders, with sizes and when they were last used, and asks for each folder whether to delete them (Enter: no). `--dry-run` only lists, as does the command without a terminal; `--yes` does not ask; with paths, only those folders. With `--older-than AGE` (`90d`, `12w`, `1y`) folders that are still there but went unused for that long are offered too; of those the settings and the record entry stay. Left alone: a folder on a disk that may not be mounted here, a folder whose box home is in use on this machine, and a push clone with commits that were never pushed (asked about by itself; with `--yes` only with `--unpushed`). What `walls moved --replace` put aside is offered as a group.

## 0.4.22 (2026-12-20)

- **`walls pull` is now `walls fetch`.** The command only fetches: it hands the remote's commits to the walled folder, and the merge is made in the box. The file it writes is now `walls-fetch.bundle`. `walls pull` still works, says the new name and does the same. The shell function `git` names `walls fetch` too; if you added it with 0.4.20 or 0.4.21, `walls setup --git-guard` writes it anew.
- **New: `walls fetch --all` brings every branch at once.** Each branch of the repository that is at a commit the folder does not have goes into the one file, with the commits the folder lacks, and the line for the box brings them all in as `origin/NAME`. What an earlier file already brought is not handed again. Tags are not brought along.

## 0.4.20 (2026-12-20)

- **New: `walls setup` offers a shell function `git` that guards walled repositories on the host.** A box can write `.git/config` and `.git/hooks` of a repository in its folder, and git on the host runs what they name. With the function in `~/.bashrc`, git in a repository that lies in a place a box can write (walls' own record says which) refuses the commands that would do so, such as `pull`, `fetch`, `push`, `commit` and `checkout`, and names `walls push` and `walls pull`. `status`, `log`, `diff`, `show`, `blame` and plain `branch`, `tag` and `remote` are still run, with hooks, the file-system monitor, the repository's pager and editor, external diff programs and signature checks switched off. Everywhere else git is as before, and `command git …` goes past the function. Setup asks at a terminal (Enter: no), adds it without a question with `--yes` or `--git-guard`, and `--no-git-guard` leaves the file alone. It is a help against a slip and no wall: it is there in interactive bash only (not in scripts, editors or other shells), and a filter that `.gitattributes` names is still run by `git status` and `git diff`.
- **New: `walls pull [BRANCH]` brings what the remote has to a walled repository without running git in it.** `git fetch` and `git pull` on the host in a walled folder would run what the box wrote in `.git/config` and `.git/hooks`. `walls pull` fetches into the push clone of the folder (the one `walls push --setup` made) with your own keys and login, and writes the commits the folder's branch lacks to the file `walls-pull.bundle` in the top of the folder. It then prints the line to run in the box, which fetches from that file and merges. The box needs neither the network nor a login for it, also for a private repository. Without BRANCH it is the default branch of the repository. Submodules are not brought along.

## 0.4.19 (2026-12-20)

- **In `walls permissions`, the hosts a box asked for that walls does not know are a list of their own.** They stand below the presets and the hosts you added, under the heading "A box asked for these; walls does not know them:", as the names alone: the words "a box asked for it; not known to walls" beside each are gone, so a long name has the line to itself. A host you tick there is then in the list above, marked "added by hand". With numbers too. The colour of the heading is the entry `heading` of `COLORS`.
- In `walls permissions`, a long host name on the list of hosts no longer pushes the columns apart. Before, one long name (a host a box asked for) made the column of names so wide that the rows of `claude`, `python` and `conda` no longer fitted and were drawn without columns. Now the names of rows that have a description make the column, and a row with a longer name has its note right after the name. When rows still do not fit, the longest is folded first.
- **`walls push --setup` for a repository that does not exist yet says how to make it.** When the fetch fails because the repository is not there, walls now shows what git said and, for an address on GitHub, the command that creates it: `gh repo create OWNER/NAME --private`, without a README, licence or `.gitignore`, since the repository has to be empty. For another host it says to create it empty there. After that the same `walls push --setup` goes through. The same is said when a later push finds the repository gone.
- **`walls moved OLD [NEW]`: tell walls that a walled folder was moved or renamed.** walls keeps what belongs to a folder by the folder's path, so a moved folder was a new one to it: no permissions, a new box home without Claude's login and conversations, no push clone. Move the folder yourself, then run `walls moved OLD NEW` (NEW is the current folder by default). The folder at NEW gets the old one's settings and permissions, its box home (the conversations Claude kept for the folder are found again), its push clone with its submodules, and its scratch folder; walled folders inside it go along. It shows what it will do and asks first (`--yes`). `walls moved` alone lists the folders walls keeps something for that are gone. If a box was started at the new place already, walls refuses, and `--replace` puts the box home made there aside under another name; nothing is deleted. Refused while a box of the folder runs on the same machine, and when OLD still exists. The old path stays on the record of places a box could write. Not carried over: today's count of Slurm submissions, and jobs submitted from the old place that have not started. The documentation has a section on it with its limitations ("A folder that was moved or renamed"), and `walls moved --help` names them.

## 0.4.18 (2026-12-19)

- **`walls setup` offers a shell function `claude`.** On a host with Slurm it can add a few marked lines to `~/.bashrc`, after which typing `claude` on the front end starts Claude Code in a box as a Slurm job of its own (`srun … --pty walls -- claude`); in a job it starts the box without a second job, and in a box it is the box's own `claude`. At a terminal setup shows the lines and asks (Enter means no), then asks for the job's time, memory and account. `walls setup --yes` adds it without asking, with 7 days and 8G; `--alias` adds it or writes it anew, `--no-alias` leaves the file alone. Not touched: a file with an alias `claude` of your own, lines of walls' own that you changed (unless you say yes or `--alias`), and the file of another shell than bash, for which the lines are shown.
- **`walls permissions` no longer shows a page after each change.** The menu is back at once, and one highlighted line below it says what was written and where: `New value slurm.max_mem = 16G written to ~/.walls/config.toml. Counts for boxes started from now on.` The next key takes the line away, and because it is below the menu nothing moves. For a list it says what was added or removed, and after a change of the hosts it adds how to start Claude again. The colour is the entry `status` of `COLORS`. A page that is read until Enter is left for what takes reading: a value walls does not take, what a box is allowed, what was refused.
- **`walls permissions` no longer shows `walls` commands.** The lines `$ walls config set …`, "The command: …" in a question, and the commands named beside "Show the list in full" and under what a box is allowed are gone, with numbers too. After the menu, the terminal shows the lines of what was written in place of the commands. The commands are in the documentation.

## 0.4.17 (2026-12-19)

- **`walls permissions` shows the result of a change on a cleared page.** Before, a choice that ran a command gave the ordinary screen back, so the result stood below whatever the terminal held already, earlier results included. Now the command and what it printed are alone on the menu's screen until Enter. A choice that prints nothing, such as No at a question, returns to the menu at once. When the menu ends, the commands that were run and what they printed are written to the terminal, as before.
- **`walls permissions` is in colour again, and the colours follow the background of the terminal.** The heading of a screen and the row the cursor is on are bright cyan on a dark background and blue on a light one; the lines around a question are yellow on dark and red on light. walls reads `COLORFGBG` where the terminal sets it and otherwise asks the terminal for its background colour; a terminal that does not say gets plain cyan and yellow. `NO_COLOR` turns colours off, as before. The colours are one table in the source (`COLORS` in `walls/menu.py`), one entry for each kind of text with a value for dark, light and unknown.
- **`walls permissions` has more air.** Every screen starts with an empty line, has another below its heading, and is set in from the edge by two spaces (in a terminal of fewer than 16 lines the heading stays at the top). What a command of the menu prints is set in and folded like the menu's own text.
- The text at the top of a screen of `walls permissions` is a list, one bullet for each paragraph, when it has more than one. On the page of a setting, what holds now stands apart below it; a list's page no longer repeats the list there, and the line "A change here is for boxes started in this folder" is gone (every change of the menu is).
- The arrow at the end of a row of `walls permissions` has no words beside it any more (`→ more`, `→ edit the list`): every arrow opens a page. The line of keys at the bottom says what the arrow opens on the row the cursor is on, as before.
- What a row of `walls permissions` says beside its label ("built in", "set for all folders", "a box asked for it", "read only") is dim and starts in one column for the rows of a screen; a row too long for that is folded as before. The colour is the entry `note` of `COLORS`.
- **What a row of `walls permissions` holds stands in one column after the labels.** A limit reads `Longest time of a job   00:15:00   →`, and a setting that is on or off reads `Slurm jobs from a box   off   →` in place of a box to tick: Enter still switches it at once (asked first when it weakens the wall), and the arrow opens its page. Boxes to tick are left where the rows are entries of a list: hosts, folders and variables. The limits of Slurm jobs are set in under the row that switches the jobs on. The numbered screens (`--numbers`) are as before.
- In `walls permissions` the heading of the first screen has no colon, and rows that do something ("Add another host", "Show what was refused", the Yes and No of a question) have no `*` in front: the empty line above sets them apart. The numbered screens keep the star.
- "Show the list in full" and "Show what was refused" are shown a screen at a time when they are longer than the terminal.

## 0.4.16 (2026-12-18)

- **The `pathways` preset holds more databases.** Besides STRING and INDRA it now opens Reactome, GTEx, ENCODE, the Human Protein Atlas, Expression Atlas and ChEMBL (at EMBL-EBI, with its download server), PubChem and Open Targets. If you allowed `pathways` before, `walls permissions` shows it as allowed in part; ticking it allows the rest. Not reached: the data files of ENCODE and the bulk files of GTEx, which are on cloud storage, and KEGG, whose interface is free for academic use only. Every host answered a query from a box under the relay on the cluster.

## 0.4.15 (2026-12-18)

- **A third preset for science: `pathways`.** `walls net allow pathways` lets Claude query STRING (protein interactions, enrichment, downloads) and INDRA (statements about mechanisms, its knowledge graph and its path search). Left out on purpose: STRING's hosts for one release, which change with every release (`string-db.org` serves the current one), and INDRA's reading service, which is made to take text sent to it. Every host was fetched from a box under the relay on the cluster.

## 0.4.14 (2026-12-18)

- **`walls push` carries the commits of submodules.** Say once where a submodule of yours is pushed, in the top folder of the main repository: `walls push --setup URL --submodule PATH`. From then on `walls push BRANCH` also pushes the commit that BRANCH records for that submodule, before BRANCH itself, and shows its commits and files with the rest before it asks. The address is the one you gave, never the one in `.gitmodules`, which a box can write. The commit goes to the default branch of the submodule's repository, or to the one named with `--submodule-branch`, and only forwards. A submodule you did not set up is left as before; walls now names it when a push moves it. A submodule inside a submodule is not carried. Before, a pushed branch could point at submodule commits that existed only in the walled folder.
- **`walls push --setup NEW-URL` changes where a folder pushes to.** Before, a folder that was set up for one address refused another, and the way out was to delete its push clone by hand. Now walls names the current address and asks; after a yes the push clone points at the new one and forgets what it knew of the old, so the next push shows everything the new repository lacks. `--yes` answers the question. It works for a submodule's address too.
- **Two presets for science: `literature` and `sequences`.** `walls net allow literature` lets Claude search and read papers (PubMed, PubMed Central, Europe PMC, bioRxiv, medRxiv, arXiv, Crossref, DOI, OpenAlex, Semantic Scholar, Unpaywall). `walls net allow sequences` opens the sequence, structure and variant databases: NCBI, Ensembl and UCSC with their REST interfaces and download servers, EMBL-EBI (ENA, InterPro), UniProt, the Protein Data Bank, AlphaFold, gnomAD, HGNC, and the download servers of the 1000 Genomes Project and the Simons Genome Diversity Project. Both are rows in `walls permissions`, with a text of their own before they are allowed. Left out on purpose: publishers' sites, Zenodo and the like, and the Amazon and Google storage that some data sets are also served from, because such a host name reaches every bucket of the store. Every host was fetched from a box under the relay on the cluster.

## 0.4.13 (2026-12-14)

- **`walls home list`** shows the box homes of your folders (0.4.12 gave each folder one of its own) with the folder each belongs to and its size; **`walls home remove [DIR|NAME]`** deletes one after a question (the home of the current folder by default). It refuses while a box with that home runs on the same machine; it cannot see boxes on other machines or waiting jobs.

## 0.4.12 (2026-12-14)

- **Each folder has a box home of its own.** The boxes of a walled folder, and the jobs they submit, get a home folder under `~/.walls/homes` that the boxes of no other folder see (`paths.own_home`, on by default). Before, all boxes shared `~/.walls/home`, so a box of one folder could leave settings, instructions for Claude, a `.bashrc` or programs that the boxes of every other folder read and ran, and could pass on what it had read to a folder with more of the network. `walls config set paths.own_home false` in a folder gives it the shared home; `--global` does so for all.
  - **Claude Code is installed and logged in for each folder.** `walls -- claude` in a folder where it is not installed offers to install it there, and Claude then asks for a login. `walls claude install`, `walls claude update` and `walls doctor` act on the home of the folder they are run in. `walls setup` no longer installs Claude Code when folders have homes of their own.
  - **If you used an earlier version, nothing changes until you choose.** Your Claude Code, login and conversations are in the shared home, and all folders keep using it. `walls setup` at a terminal asks whether to give each folder a home of its own (Enter keeps it as it is); `walls setup --own-home` and `--shared-home` say it outright, and `walls config set paths.own_home true` in one folder changes that folder alone. Until you have chosen, each start says in one line that the home is shared. Nothing in the shared home is deleted or moved: conversations kept there are not shown in a new home, and a folder can be given the shared home back.
  - `walls permissions` shows it as the row "Box home" on the first screen. Changing to the shared home is asked for first.
  - What Claude is told in a box (`/walls/info/info.txt`) says whether its home belongs to the folder or is shared.

- **Four more settings can be set for one folder**, where before they could only be set for all folders: `path.parents` (whole folders around the folders on your PATH that a box can read; a folder's own add to those for all folders), `launch.allow_shared_keyring`, `slurm.allow_shared_pid` and `install.allow_writable`. The last three switch a refusal of walls off. Set for one folder, they no longer weaken the others: `walls config set launch.allow_shared_keyring true` in the folder, without `--global`. The messages that name these settings now give the command for the folder first.
- `walls permissions` holds three of them: "Whole folders around PATH folders" on the Folders screen, "Slurm in a box that shares the machine's processes" on the Slurm screen, and a new row "Keyring" on the first screen. `install.allow_writable` is for developing walls itself and is not in the menu.
- **`walls menu` is gone.** It was the name `walls permissions` had in 0.4.8 and still worked; use `walls permissions`.

## 0.4.11 (2026-12-14)

- **`walls permissions` holds the settings of permissions only, and nothing in it is a command to type.** "All settings" is gone, and with it every row marked "(by command)". The menu has four screens: Network, Folders, Slurm jobs and, new, Variables (the variables of your shell that are handed to a box, `shell.env_pass`: a name that looks like a login or a token is said to). Folders also holds "Programs of this machine in a box" (`path.mount_host_path`) and says what a box reads with it. Slurm jobs says the limits for all folders together and that a higher limit of the folder raises them. Left out, and set with `walls config`: how a box looks (prompt, aliases), the image, where walls keeps its files, the limits for all folders together, and every setting that switches a check of walls off. The settings page marks them "Not in `walls permissions`".
- `walls permissions` is in the terminal's own text colour again (0.4.9 made it cyan): with a screen of its own, the menu no longer needs a colour to be told from what commands print. The row the cursor is on is bold and rows that cannot be chosen are dim; `NO_COLOR` turns both off.
- `SLURM_ACCOUNT` is among the variables of your shell a box gets by default (`shell.env_pass`), so a box started with `SLURM_ACCOUNT=name` can read which account that is. It is a name, not a login, and it does not choose the account of a job from a box: that stays `slurm.account`, and a job that asks for another account is refused as before. Like the other names walls hands over by default it cannot be taken off the list by a setting; a box does not get it when the variable is not set in the shell walls is started from.
- `walls permissions` asks again when a typed value is refused (a folder that does not exist, a host walls does not take, a number that is none), until Enter alone is given. "Show what a box started here is allowed" is shown a screen at a time when it is longer than the terminal: Enter for the next part, q for enough.
- The text of `walls permissions` is folded between words: paragraphs, rows (a long row goes on under its own words and is no longer cut at the edge of the screen), the questions, the numbered screens and what the menu says on the ordinary screen. The width is the terminal's, at most 100 characters, and 80 when it cannot be detected. A command line the menu shows is left whole, to copy.
- Navigation of `walls permissions`, after a review of every screen:
  - The left arrow goes back and no longer quits from the first screen; `q` quits.
  - The cursor stays on the row it was on when a list grows or shrinks (before, it could land on another row, where Enter took a tick away).
  - Choosing the one of several that holds already does nothing (before: "It is so already." on the ordinary screen and a wait for Enter). The one exception leads on: "Only the hosts on the list" opens its list.
  - The last line says what the keys do on the row the cursor is on: "Enter untick", "Enter tick (asked first)", and "→" only where a row opens something.
  - A row that is set for all folders or built in is dim and cannot be chosen. No row prints a command for you to run.
  - A removed entry is marked "removed just now" on every list.
  - "Enter: back to the menu" is taken away once Enter is pressed, so it no longer piles up between the commands that stay on the screen.
  - The list of hosts tells "same network as this machine" from "no network" when it says the list is not in force.
  - The prompts for typed text say what is asked for and "(Enter: cancel)".
  - With `--numbers`, the question before a host is allowed shows the same text on what it risks.
- **`walls permissions` changes the permissions of the current folder only.** Every change is written for the folder the menu is run in; it no longer asks "Where should it count?", and no longer says that a change counts for all folders because no box was started there. What is set for all folders is shown, marked "set for all folders", and cannot be chosen. The first change made in a folder puts it on the record of walled folders (`walls config walled`), as starting a box there would; opening the menu and looking records nothing. In a folder walls starts no box in, such as the home folder, the menu says so and ends.
- **The network is a setting of a folder too.** `apptainer.network` and `network.allow` can now be set for one folder: a folder's own kind of network counts in place of the one for all folders, and its own hosts add to those for all folders. **`walls net allow` and `walls net remove` now act on the current folder**; with `--global` on all folders, as before (`--folder DIR` names another). `walls setup` still writes for all folders. `walls net remove` in a folder leaves what is allowed for all folders and names the command for it. `walls net list` shows what boxes started in the current folder reach. Before, both settings were for all folders only. A folder's hosts keep order between your projects and are not a wall between their boxes: all boxes share one home folder, so a program in one box can leave something that runs in a box of another folder and uses the hosts allowed there. `walls claude install` and `walls claude update` use the hosts for all folders. A configuration with a network setting of a folder is refused by walls 0.4.9 and earlier.
- **Every question before a change in `walls permissions` is yes or no on a screen of its own**, chosen with the arrow keys, not only the one before a host is allowed: it says what the change gives a box, for which folder, and the command. The word `yes` is typed only with `--numbers`.
- In `walls permissions`, the hosts a box asked for are those asked for by boxes of the current folder, and "Show what was refused" runs `walls net log --here --summary`.
- **Allowing a host in `walls permissions` is asked on a screen of its own.** It says what allowing it risks: a text of its own for `claude`, `python`, `conda` and `github` and for each of their hosts, and a general one for a host walls does not know. You choose with the arrow keys between "Yes, I know HOST and that having Claude connect to it is in my best interest." and "No, do not allow HOST", set between two lines of `=`. The word `yes` is no longer typed for this. The cursor starts on No, and keys typed before the question was shown, or in its first half second, are dropped.

## 0.4.10 (2026-12-13)

- A preset of which only some hosts are allowed (`[-]`) names its hosts under it, each with a box of its own, and says how many are allowed ("2 of its 4 hosts are allowed"). What the rest is can be read before it is allowed; one host can be allowed or removed alone, or the preset's row allows the rest. Before, the row said only "part of it is on the list".

## 0.4.9 (2026-12-13)

- **`walls menu` is now `walls permissions`**, which says what it is for. `walls menu` still works. Its first screen is headed "Permissions for box in FOLDER:" and nothing else. The screen no longer holds "Claude Code" (install and update) and "Check the installation": those are `walls claude install`, `walls claude update` and `walls doctor`.
- **`walls permissions` is moved in with the arrow keys and shows what holds.** A setting is a row with its state: `(x)` for the one of several that counts (the network: same as this machine, none, or only the hosts on the list), `[x]` for what is on (a preset, a host, a folder, Slurm jobs). Enter chooses or ticks, the right arrow opens what a row leads to (the list of hosts), the left arrow goes back. Rows that do something else ("Add another host", "Check the installation") are a block of their own after one empty line, each with a `*`, and each says what it does. The words in brackets after a line ("[so now]", "[on the list: choose to remove]") are gone. The screens are coloured, to set them apart from what commands print (`NO_COLOR` turns it off).
- The menu has the terminal's screen to itself, so only the list that can be acted on is in sight. A choice that runs a command gives the ordinary screen back, where the command and what it printed stay; Enter returns to the menu. After the menu, the terminal shows the commands that were run and nothing of the menu.
- The question before a change that weakens the wall reads "Type yes and Enter to change it, or just Enter to cancel".
- Hosts that a box asked for and was refused are rows of the list of hosts, without a tick, in place of a list to read and a name to type. Only names on port 443 are shown, sorted by name, at most 15. Ticking one shows the command and the host and takes the word `yes`, like every change that weakens the wall.
- An entry of a list (a host, a folder, a partition) is removed by taking its tick away. It stays in sight on that screen, to put back.
- `walls permissions --numbers` asks numbered questions as 0.4.8 did, with the same rows. Without a terminal, with `TERM=dumb` and in a terminal of fewer than 12 lines that is used by itself.
- The keys are read with Python's standard library, no new dependency. Run through `srun --pty` on a compute node: keys one at a time, all at once, in pieces 5 and 60 ms apart, with answers of the terminal between them, with the window resized, and Ctrl-C; the terminal was put back each time. When the pieces of an arrow key arrive more than 0.15 s apart the arrow is lost and Enter acts on the row the cursor is on; a change that weakens the wall still takes the typed word.
- Not yet tried: the menu at a real terminal by someone new to walls, inside tmux, and while a job's step is cancelled.

## 0.4.8 (2026-12-13)

- **`walls menu`**: the common settings as numbered questions, for people who do not want to learn the commands. Network (limit it, allow and remove presets and hosts), folders a box can read or write, Slurm jobs and their limits, what a box started here is allowed, what was refused, the installation check, Claude Code, and every setting by group. A number and Enter chooses. Each change is made by the `walls` command that does it, which is shown first, so the menu teaches the commands. A change that weakens the wall, allowing a preset or a host included, is shown in full first and written only after the word `yes` is typed. Settings that switch a check of walls off are shown with their command and are not changed in the menu.
- `walls config --help` lists every setting with a few words on what it is, by group, and the documentation has a page of all settings. Both come from one table in the program.
- Not yet tried: the menu by someone new to walls.

## 0.4.7 (2026-12-12)

If you set walls up before: nothing changes until you run `srun --pty walls setup` and choose 1 or 2. After that, boxes start on compute nodes only, and Claude cannot reach GitHub or other sites until you allow them.

- **A new setup limits the network.** `walls setup` asks how much of the network Claude may use: only its own service, or also downloading Python and conda packages (the default). Boxes then reach only the hosts on the list (`apptainer.network = relay`). Without a terminal or with `--yes` a new setup gets "packages"; `--network own|packages|all` says it outright. A setup made by an earlier version is not changed: it is asked (default: keep as it is) when you run `walls setup` at a terminal, and every start says in one line that the network was never chosen.
- **Presets of hosts**, so nobody has to know host names: `walls net allow python` (or `conda`, `github`, `claude`, or a host name), `walls net remove`, `walls net list` (`--presets` shows what each opens). They take host names on port 443 only. `github` and a host walls does not know are asked for first, because data could be sent there.
- `walls net log --summary`: one line per refused host with what walls knows about it. It names a command for presets only, never for a host a box chose.
- Claude Code is installed and updated under the relay (`walls setup`, `walls claude install`, `walls claude update`), without `--with-network`. Hosts the list lacks are named and asked for, for that one box.
- The text a box is given and `walls doctor` name the new commands. `walls doctor` warns when the list lacks hosts Claude Code needs to log in and update.
- The quick start is `srun --pty walls setup`. On a cluster front end a new setup stops before it asks, creates or writes anything and says to run it on a compute node, because a box with a limited network cannot start there.
- `walls net allow` does not take a name of the local network or one that can be read as an address (`localhost`, `login1`, `0x7f.1`); `walls config add network.allow` still does.
- `walls setup`, `walls claude install` and `walls claude update` no longer refuse to run when typed in a folder that holds the walls installation, such as the home folder with walls installed by pixi or conda ("the Python that runs walls is in a folder a box can write to"). Their box gets a folder of walls' own, not the current one.
- Known limits: the `python` preset could not be tried to the end, because PyPI was unreachable from the cluster on the day (its hosts are the two PyPI serves from).
- `walls setup` and `walls claude install` no longer say that Claude Code is installed when the installer's download failed (a refused or failed download ended as a success); they look for the program.
- With `apptainer.network = relay`, the refusal on a host that gives a box no process list of its own (a cluster front end) names `srun --pty walls` and no longer the ways around it, and the relay's own refusal no longer suggests setting the network to `host`.

## 0.4.6 (2026-12-12)

- Claude Code with a login was run in a box with the instructions file of 0.4.5: asked to fetch a host that is not on the relay's list, it read `/walls/info/info.txt`, named the limit and stopped; with the host's network it fetched the page. This was listed as not yet tried in 0.4.5.
- Documentation: the overview showed `walls config get network.allow --global`; `get` takes no `--global`. The installation commands are those of the released package (`pip install walls`, `conda install -c munch-group walls`).
- A release on GitHub now has the notes of its version from `CHANGELOG.md` as its text; it was empty.

## 0.4.5 (2026-12-12)

- Claude Code in a box is told that it is in one. A short, fixed file at `/etc/claude-code/CLAUDE.md` in the box (where Claude Code reads instructions for every session) points to `/walls/info/info.txt`, which says what this box allows under the settings it was started with: folders, network, Slurm, git, and the command you would run on the host to allow more. `walls-info` prints it in a box, and `walls --dry-run` shows it on the host. The box of a job has a text of its own. Turn the instructions file off with `claude.instructions = false`. Every box has `WALLS_BOX=1`.
  - Known limits: that Claude acts on the file was not yet tried with a login (it opens and reads it). An image's own `/etc/claude-code` is covered while the setting is on. Folders under `~/.walls/info` are not removed.
- `walls net log` shows what boxes asked the network relay for and did not get: the time, the target as `host:port`, the reason and the walled folder. With it you can see which entry a program needs in `network.allow`. A target is recorded once per box and connections that were made are not recorded. The log is `~/.walls/net/relay.log`.
- Claude Code was run under `apptainer.network = relay` with `api.anthropic.com:443` as the only entry of `network.allow`: it starts and answers. This was listed as not yet run in 0.4.4; the overview says so now. `git` over https works through the relay with the repository's host on the list (`github.com:443`).

## 0.4.4 (2026-12-12)

- New value `relay` for the global setting `apptainer.network`, and a new global list `network.allow`: a box without network that can connect to the `host:port` entries of the list and to nothing else. walls runs a relay on the host for each box and points the box's proxy variables at it. Not on the list means refused: other hosts, other ports of a listed host, IP addresses in place of names, plain http; there are no wildcards, and the list is empty until you fill it. On a host with a proxy the relay goes through it. The box of a job has no network. `relay` is refused with `--no-private-pid` and needs perl in the image. See "Network" in the overview and "The relay" in the technical page.
- A job is no longer handed proxy variables that point at its box's relay.

### Known limits

- A box under `relay` can still send what it reads to any host on the list that takes uploads; `none` is the setting for a box that must send nothing.
- The relay was run for real on compute nodes that reach the internet through a site proxy. Its direct path (a host without a proxy) is covered by unit tests only, and so is a listed name that resolves to an address of the host.
- Claude Code itself was not yet run under the relay.

## 0.4.3 (2026-12-12)

The same as 0.4.2. Version 0.4.2 reached PyPI only: its conda package was not built, because the release workflow had an error, which this release corrects.

## 0.4.2 (2026-12-12)

- `sbatch --group FILE` in a box submits several jobs together or none of them. FILE holds one `sbatch` command line per line. Every line and the sum of all lines are checked against the limits first; the lines are then submitted held and released together when Slurm has taken them all. If a line is refused on the way, the lines before it are stopped before they run. `--dependency=afterok:%1` on a line names the job of line 1. `--test-only --group FILE` checks without submitting. `%N` is read on the line, not in a `#SBATCH` line of a script. Beside `--group` only `--parsable` and `--test-only` may stand, and a line may not use `--wait`. A group has at most 32 lines, and its file and scripts together at most 8 MiB. When Slurm answers so slowly that the lines cannot all be submitted within six minutes, the group is refused (later). How it is done is in the technical page of the documentation.
- `walls doctor` shows a folder of the host `PATH` that is left out of a box (on most hosts `~/.local/bin`) as a note, not as FAIL.
- The documentation has a technical page: how walls confines a box, route by route, and what stays open.

### Known limits

- A box with the host's network can reach what your account can reach (`apptainer.network = none` closes that, and leaves a box without network). A setting that lets a box reach a list of hosts only is not part of this release.
- Slurm access was run for real on Slurm 25.11 only.
- Of `sbatch --group`, the cases that need a Slurm that misbehaves (a release that fails, a line that is not answered) are covered by unit tests only.

## 0.4.1

Released as 0.4.1; there was no release 0.4.0.

### Upgrading from 0.3.x

Jobs that a box of 0.3.x submitted and that start after the upgrade run: tried with a job held by a dependency, in both directions (a job of 0.3.4 started by this version, and a job of this version started by 0.3.4). Such a job starts with the mounts and the image stored at its submission. This version checks them again at the job's start, so a job whose image lies in a walled folder, or whose mounted folder has become a link or is gone, does not start and says so in `walls-job-log`. The simple way: let the pending jobs of your walled folders finish or cancel them, end running boxes, then upgrade.

Going back is limited: 0.3.4 refuses to start on a `~/.walls/config.toml` that holds a setting it does not know (`apptainer.network`, `push.allow_old_git`, `path.parents` and the other new ones), so remove those first.

### Other changes

- The glibc warning at launch says how many host programs it is about, from what `walls doctor` last found, and is not shown when doctor found none. A launch still opens no program file itself.
- A warning at every launch when a folder on your host `PATH` can be written by a box: walls runs nothing from there, but your own shell does.
- `walls doctor` has a `network:` line that names your own programs listening on the host (program and port), since a box with the host's network can connect to them.
- New global setting `apptainer.network`: `none` starts every box without network, and the box of every job a box submits. The Slurm commands in a box keep working. `walls claude install` and `update` then need `--with-network`. Off by default.
- A box and the jobs it submits run in the host's time zone (`TZ` is set from the host's `TZ` or `/etc/localtime`). Before, a box was on UTC. The daily Slurm limits still count by UTC days.
- The default image source is a fixed release, `docker://mcr.microsoft.com/devcontainers/base:ubuntu26.04`. Before it was the tag `ubuntu`, which follows the newest Ubuntu LTS, so a pull could give another system from one day to the next. An image already pulled is not changed.

### Hardening (see OPEN-ITEMS-PLAN.md, part C)

- `sbatch` in a box: when the record of jobs cannot be written, the answer is a refusal (`later`, exit 75) and no longer "internal error in the Slurm broker". Nothing was submitted in either case.
- A box no longer runs on when walls is killed with `kill -9` or by the out-of-memory killer: a guard process beside every box ends it then, as walls does on TERM. Seen on the front end and a compute node.
- The check before Slurm access is given also covers the box and job launches that are then used (it looked at a first one built for the check), `/var/run/munge`, and the folder of `socket=` in the site's `AuthInfo`.
- **Changed behaviour:** `walls push` refuses a git without the security fixes of May 2024 (older than 2.45.1 and not one of 2.39.4, 2.40.2, 2.41.1, 2.42.2, 2.43.4, 2.44.1; `push.allow_old_git` overrides), and a walled repository whose `.git` is a file or a link or has parts that lead out of the walled folder (a linked worktree, `commondir`, alternates, linked `objects` or `refs`). Before, a box could point `.git` at another repository of yours and offer its commits for pushing. git never fetches lazily for walls (`GIT_NO_LAZY_FETCH`). `walls doctor` lists the hooks and the settings in the walled repository that run programs.
- The broker: a request and its script have two minutes in all to arrive (before, a client that sent a byte a minute held a connection for as long as it liked); a Slurm command that writes more than 64 MiB is stopped and counts as failed, so a list of jobs that was cut off never passes for the whole list; a job makes its work folder and its variables file under names nobody can make first (with a `TMPDIR` shared between jobs, the fixed names of before could be another user's).
- A job's record held the variables of its box, with their values, for `slurm.keep_days`. Once a job is over the values are now removed and only the names are kept (`env.names`); this happens when a box with Slurm access starts and with `walls slurm prune`. A job started again by hand after that refuses to run. `broker.log` no longer keeps the values of `--export` or the text of `--wrap`.
- **Changed behaviour:** in a box, `scancel`, `scontrol show job` and `walls-job-log` work only on jobs of the box's own walled folder. Before, a box could cancel, show and read the log of every job any box had submitted. Jobs that 0.3.x submitted can be handled from any box for `slurm.keep_days` days after the first box of this version.
- **Changed behaviour:** in a box, `squeue` and `sacct` show only fields on a list: not a job's command, submit line, working folder, script, output paths or comments (a box sees all your jobs there, also the ones you submitted yourself). `--format`, `--Format`, `--sort` and `sacct --format` are checked against the list, `--json` answers are written again from allowed keys, `--yaml` is refused. The calls gwf makes are on the list.
- A job counts as this ledger's only when its working folder is the ledger's folder for it. Before, the comment `walls:N` decided alone, and with two `WALLS_HOME`s (both number from 1) a box of one could cancel a job of the other. Jobs of another ledger still count against the user's totals. This needs `squeue --json` (Slurm 21.08 or newer).
- **Changed behaviour:** after a submission walls reads the job back from Slurm to check it against the limits. When that `squeue` failed, the job passed unchecked. It is now asked three times, and a job that still cannot be read is stopped before it runs (`sbatch` answers "later", and the submission stays counted). A job that has started by then goes on, with a warning.
- When walls is told to stop, a program in the box that goes by the name of one of Apptainer's helpers (`squashfuse` and others) is now ended too, once the box is gone. Before, it was passed over, and in a box started with `--no-private-pid` it ran on.
- The reader behind the glibc check (`walls doctor`, the launch warning) reads only regular files and a bounded amount of each. Before, a pipe in a `PATH` folder made it wait for ever, and a file with a made-up header could make it read gigabytes; a box writes the files of a `PATH` folder inside its walled folder.
- **Changed behaviour:** a proxy variable whose value holds a login (`http://user:password@proxy`, any `@` in the value) is no longer passed into a box, also not through `shell.env_pass`. Before, Apptainer handed it to every box. walls names the variable at the start. Proxy variables without a login are passed as before. The README said the proxy variables were not set in a box; that was wrong and is corrected.
- **Changed behaviour:** a box that shares the host's processes (`--no-private-pid`, as on a cluster front end) gets no Slurm access: `walls --slurm` refuses to start there. Such a box can signal the `squeue` and `sbatch` walls runs to keep the limits. The new global setting `slurm.allow_shared_pid` allows it, with a warning at each start. At each start with Slurm access walls also measures that a box really gets a process namespace of its own (a site can make Apptainer ignore `--pid`) and refuses when it does not.
- **Changed behaviour:** on a host where walls cannot give a box a session keyring of its own, no box is started (before: a warning, and the box shared the keyring of the shell). This holds for a launch, `walls setup`, `walls claude install`, `walls image pull` and `build`, and for the job of a box. `walls doctor` reports such a host and goes on without running a program of the image; before, doctor ran the image's programs with the shell's keyring. The new global setting `launch.allow_shared_keyring` starts boxes there anyway.
- **Changed behaviour:** for a host `PATH` entry `.../bin`, the folder it lies in is mounted only when it is named in the new global setting `path.parents` (default `~/.pixi`). Before, it was mounted for every such entry, which showed a box whatever else the folder held (`~/.cargo/credentials.toml` beside `~/.cargo/bin`). Programs of a conda installation outside the walled folder, of `~/.cargo`, `~/.local` and the like stop working in a box until their folder is named: `walls config add path.parents FOLDER --global`. walls says which entries are affected, once per walled folder, and `walls doctor` lists them. An environment inside the walled folder is not affected.
- Warnings at launch, `--dry-run`, `walls doctor` and error messages print names of folders and programs with control characters replaced by `?`. A box chooses the names in its folder.
- Jobs from a box are submitted with `--no-requeue`, and a job that Slurm starts a second time refuses to run. Before, a job requeued after a node failure ran its whole time limit again without being counted against the limits.
- With Slurm access on, a missing image file is reported as missing, not as an image without perl.
- `walls push` lists every file a push changes, and prints the files. Before, for a branch that was new on the remote, the files and the warning for files that act by themselves came from a comparison with one commit chosen by its date, which a box sets; a history built for it hid a `.github/workflows` file. Now the list is the union over every commit the new ones start from and every new commit against each of its parents. For a branch that is new on the remote the warning looks at the whole branch. Names are compared without regard to case.
- `walls push` checks every object it fetches from the walled repository (`fetch.fsckObjects`) and shows git's own reason when a fetch is refused.
- walls records every folder it walls and every read-write mount it gives (`~/.walls/walled`, listed by `walls config walled`). What lies in such a place is treated as something a box may have prepared, also by a launch in another folder: all boxes share one box home. The record is filled once from what earlier versions left (folders with settings, the Slurm ledger, push clones, scratch folders). The first check to use it is the lookup of `apptainer`; a program is also passed over when a link on the way to it lies in such a place.
- `walls image build` refuses a definition file that lies where a box can write: building it runs it on the host. `--allow-box-file` shows the file and asks, and still refuses `%setup`, `%pre`, `%files`, `%appfiles` and bootstraps other than a registry. For your own definition file, host sources in a place a box can write need `--allow-box-sources`. A file that is not a definition is refused.
- walls refuses to start a box when its own installation (Python, package, command, module path) lies where a box can write, or a read-write mount lies inside it. Before, only Slurm access looked. New global setting `install.allow_writable` for developing walls. `python -m walls` with the current folder on the module path is refused at start; use `walls` or `python -P -m walls`.
- Programs walls starts on the host (`bash`, `git`, `unshare`, the editor, Apptainer) are looked up outside every folder a box can write and get an environment built from a list. Before, a `bash`, `unshare` or editor planted in the project's environment was run on the host, and `APPTAINER_BIND` mounted a folder into the box unseen by every check (seen on the cluster). `APPTAINER_BIND`, `APPTAINERENV_*` and `GIT_SSH_COMMAND` set in the shell no longer have an effect; `walls doctor` lists them.
- `walls config edit` starts the editor itself, in `~/.walls`, and refuses an `EDITOR` in a folder a box can write.
- Mounts no longer follow links a box made. A host `PATH` entry that leads out of a folder a box can write is skipped with a warning; a mount asked for through such a link is refused (at launch and in `walls config set`/`add`); a configured mount that later became a link stops the launch. Before, a box that turned `env/bin` into a link to another folder got that folder mounted in the next box (seen on the cluster).
- Paths with `,`, `:`, `\`, `"` or a control character are never handed to Apptainer, which splits a mount at commas.
- The image must be a file outside every folder a box can write. `walls --image ./env.sif` in a walled folder is refused; keep images in the images folder.
- `/run/munge`, Slurm's run folders and `~/.walls` are never mounted, with or without Slurm access.
- A job from a box checks its mounts and image again when it starts.
- The Slurm enable check also counts every folder walled before, and links on the way to a program.
- A box no longer holds the terminal walls was started from: it gets a session and a pseudo-terminal of its own, and walls copies bytes between the two. Before, a box could put characters into the terminal's input, which the shell ran after the box had ended (seen on the cluster, front end and compute node; also with output redirected, through `/dev/tty`). This holds for every box, for `walls setup`, `walls claude install` and `update`, and for `walls image pull` and `build`. Ctrl-Z now suspends the program in the box, not walls.
- The session keyring is replaced before walls first runs a program from an image (it was after the probes for glibc and perl); the probes get a session of their own and no site bind paths.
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
- `slurm.partitions` accepts plain partition names only; an entry with other characters is refused when it is set.
