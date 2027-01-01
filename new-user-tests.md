# Testing walls as a new user

For the version after 0.8.1, which brings its own `git` and `gh`. What was found with 0.8.1 is at the end. Part A installs walls in an empty home folder, as a colleague would, without touching your own setup. Part B tries a fresh clone in your own account. Run everything on the cluster front end, outside any walls box.

Finish part A before inviting colleagues. Part B can come later.

Rehearsed in a box on 2027-01-01 with stand-ins for Slurm and the image: making the empty home, `walls setup` without the image, and the start of the function `claude`. Everything else here is untried.

## Part A: a new user

### A1. Make an empty home folder

In your normal terminal:

```bash
N=$HOME/walls-newuser
mkdir -p $N/.pixi/bin $N/myproject
cp -r /etc/skel/. $N/
cp "$(command -v pixi)" $N/.pixi/bin/
echo 'export PATH="$HOME/.pixi/bin:$PATH"' >> $N/.bashrc
```

Define the command that opens a terminal as the new user. Do this again in every normal terminal you use for the test:

```bash
newuser() { (cd $HOME/walls-newuser && env -i HOME=$HOME/walls-newuser USER=$USER LOGNAME=$USER TERM=$TERM LANG=$LANG SHELL=/bin/bash PATH=/usr/bin:/bin bash -l); }
```

### A2. Install and set up

```bash
newuser
echo $HOME
command -v srun apptainer
pixi global install -c conda-forge -c munch-group walls
walls --version
walls setup
exit
```

- [ ] `echo $HOME` ends in `/walls-newuser`. If not, stop: the rest would change your own setup.
- [ ] `command -v` shows both `srun` and `apptainer`.
- [ ] `walls --version` says the new version. If it says 0.8.1, wait a few minutes and run `pixi global update walls`.
- [ ] `walls setup` asks nothing.
- [ ] It ends with these two lines:

```
Fetching the Linux image... done.
Open a new terminal, go to your project and type: claude
```

### A3. Start Claude for the first time

`newuser` now stands for the new terminal:

```bash
newuser
cd ~/myproject
claude
```

- [ ] A Slurm job starts.
- [ ] walls offers to install Claude Code. Press Enter.
- [ ] The installation finishes and Claude asks for a login.
- [ ] The login works and Claude answers.

### A4. Check the wall

At Claude's prompt:

```
! touch inside.txt
! touch ../outside.txt
```

- [ ] The first works.
- [ ] The second fails.

Quit Claude. In the same folder, still as the new user:

```bash
walls check
srun --pty walls check
```

- [ ] On the front end no line says `FAIL`. "host processes" warns that boxes cannot start there.
- [ ] `srun --pty walls check` says `ok` for "host processes".

### A5. A clone, without a GitHub login

Still as the new user, who has no `gh` of their own:

```bash
cd
command -v gh
git clone https://github.com/munch-group/geneinfo.git
cd geneinfo
claude
```

- [ ] `command -v gh` shows nothing, or one that belongs to the system.
- [ ] Question 1, on `walls push` and `walls fetch`: press Enter. It ends with "done."
- [ ] Question 2, on reading the repository on GitHub: press Enter.
- [ ] "You are not logged in to GitHub here. Log in now?": press Enter. `gh` may ask whether git is to use this login; then it shows a code and an address. Open the address in the browser on your own computer and type the code.
- [ ] No user name is asked for, and Claude starts (after the installation and login for this folder).

At Claude's prompt:

```
! command -v gh
! gh repo view munch-group/geneinfo
```

- [ ] The first shows a `gh` in walls' own environment, `.../.pixi/envs/walls/bin/gh`, or `/walls/gh/gh`.
- [ ] The second shows the repository.
- [ ] It still does in a box that has been open for more than eight hours.

Quit Claude and leave the new user:

```bash
exit
```

The login is in `~/walls-newuser/.config/gh/hosts.yml`, as text. Whoever has that file can use your GitHub account.

## Part B: a fresh clone in your own account

### B1. Upgrade

In your normal terminal:

```bash
pixi global update walls
walls --version
walls setup --alias
```

- [ ] `walls --version` says the new version.
- [ ] `walls setup --alias` says that it added the function `claude`, and ends with "Open a new terminal for this to take effect."

`--alias` sets the time, memory and account of the job back to the defaults.

### B2. Clone, and answer the two questions

Open a new terminal and go to a folder where you keep projects:

```bash
git clone https://github.com/munch-group/geneinfo.git geneinfo-test
cd geneinfo-test
git reset --hard HEAD~1
claude
```

The `git reset` puts the clone one commit behind, for B4. Run it before the first `claude`: after that, the function `git` refuses it in this folder.

- [ ] Question 1, on `walls push` and `walls fetch`: press Enter. "Fetching the repository..." appears and ends with "done."
- [ ] Question 2, on reading the repository on GitHub: press Enter. If you are not logged in to `gh`, walls offers the login; otherwise nothing more is said. It is not asked if your settings already let boxes read this repository.

### B3. Read GitHub from the box

At Claude's prompt:

```
! gh repo view munch-group/geneinfo
```

- [ ] It shows the repository.

Quit Claude.

### B4. Get the missing commit

On the front end, in `geneinfo-test`:

```bash
git log --oneline -2
walls fetch --complete
git log --oneline -2
```

- [ ] A short Slurm job runs.
- [ ] The second `git log` shows a newer commit at the top than the first.

### B5. Start again

```bash
claude
```

- [ ] The two questions are not asked again.

## Afterwards

These folders are no longer needed once you are done:

- `~/walls-newuser`: everything from part A, including an image that may take a few GB, and a GitHub login (see A5)
- `geneinfo-test`: the clone from part B

walls also keeps a box home and a push clone for `geneinfo-test` under `~/.walls`. Once the folder is gone, `walls prune` finds them and asks before it deletes anything.

## Notes

Write down what looked odd or was hard to understand, with the command and what it printed:

-

## Found with 0.8.1 (2027-01-01)

Run up to and including B2. It worked, but for these, which are changed since:

- A4: `walls check` on the front end said `FAIL` for "host processes". It is a warning there now.
- B1: `walls setup --alias` ended with "Open a new terminal, go to your project and type: claude".
- B2: without `gh`, reading GitHub was not offered. With a `gh` that was not logged in, walls asked for a user name, and then `claude` did not start.
- B2: the line "A box could write this folder before, and so this address" is gone.

## Found with 0.8.2 (2027-01-01)

- A5: `gh repo view` in the box said "HTTP 401: Bad credentials". A login of a recent `gh` expires and is replaced; walls read it only when the box started. Confirmed from the times: login 12:11:39, valid for 8 hours; box started 20:09:13; refused 20:13:45.
- B4: `walls fetch --complete` failed in its Slurm job: "the only container runtime on PATH is /usr/bin/apptainer, which is in a folder a box can write to".
