# Plan: a box home of its own for one folder

Status: built 2026-12-14 (step 8 as `walls home list` and `walls home remove`, which sees running boxes on the same machine only). The owner decided (2026-12-14): a switch per folder (`paths.own_home`), an installation and a login of Claude Code for each home, and, other than recommended below, **a home of its own is the default**, with users of earlier versions offered the change and left as they are until they choose. What was built differently from the steps: the home of a folder is worked out where the settings of a folder are (`walls.config.effective` names it as `paths.home`), so the callers did not change; the box that installs Claude Code has a work folder for each home; `walls -- claude` offers the installation where it is missing. Real runs: `test/cluster/ownhome.py`, `TESTED.md`.

## What it is for

Every box has the same home today: `paths.home`, by default `~/.walls/home`, mounted as `/home/USER` in each box, read and write. Two open items come from that:

- A folder's own list of hosts is not a wall between folders. A box of folder A, which may reach few hosts, can leave what it read in the shared home, and a box of folder B, which may reach more, can send it on.
- An earlier box can mislead a later one: `~/.claude/CLAUDE.md`, `~/.claude/settings.json`, `~/.bashrc` and `~/.local/bin` are read or run by every later box, in every folder.

With a home of its own, the boxes of one folder and their jobs share nothing writable with the boxes of other folders, apart from what the owner mounts into both (`mounts.rw`).

What it does not change: scratch is per folder already (`paths.work/<name of the folder>`); boxes of the same folder still share their home, so an earlier box of a folder can still mislead a later box of that folder; code a box plants in the walled folder itself still runs on the host if the owner runs it.

## Decisions for the owner

1. **How it is switched on.** Recommended: a switch, `paths.own_home = true` for a folder, and walls picks the place (`~/.walls/homes/NAME`, with the name walls already uses for the folder's scratch). The alternative is to let `paths.home` itself be set per folder to any path. A switch is what a menu can offer and leaves no path to get wrong; the free path is more to check (it must not lie in a walled folder, in another home, or on a file system the compute nodes do not see).
2. **Claude Code in an own home.** Recommended: its own installation and its own login. `walls claude install` run in the folder installs into the folder's home, and Claude asks for a login at the first start there. The alternatives weaken what the home is for:
   - mounting the shared installation read-only saves about the size of one installation per folder, but Claude Code updates itself in place and would have to be kept from it;
   - copying the login from the shared home saves a login, but whether two homes can hold the same login without one ending the other's session is not known and would have to be tried.
3. **Whether it becomes the default.** Recommended: not in this step. New folders keep the shared home; the menu offers the own one. Making it the default changes every new folder's first start (an installation and a login each) and should wait until 1 and 2 have been used for a while.

## Steps

1. **One function for "the home of this folder".** Today seven places read `cfg["paths"]["home"]` directly (`launch.py`, `provision.py`, `walled.py`, `cli.py`). They go through one function that takes the folder. With no setting, nothing changes. Unit tests for both cases at each caller.
2. **The record knows every home.** The places a box can write are worked out on a compute node from the record of walled folders alone, without the configuration. So an own home is put on the record (kind `home`, which exists) when it is made, and the checks that keep walls' own files, the images and mounts out of "places a box can write" then cover it without further change. To check: `protected_dirs`, `walled.places`, the check of the installation, and `walls config walled`, which lists and drops entries.
3. **Making the home.** At the first start of a box in a folder with the switch on: the folder `~/.walls/homes/NAME`, mode 0700, with the same first `.bashrc` as the shared home. Refused, with the reason, when the place exists and is not a folder of the owner's, or is a link.
4. **Claude Code.** `walls claude install`, `walls claude update` and `walls doctor`, run in the folder, act on the folder's home. A start of `claude` in a folder whose home has no Claude Code says so and names the command, as today for the shared home. Under a limited network the installation needs the `claude` preset for that folder, as today.
5. **Jobs.** A job's box gets the home of the box that submitted it. To read first: where the job's record keeps the home today (`spec.json`), and whether a job started by an earlier walls version, or a job whose own home was removed before it started, is refused with a reason.
6. **What Claude is told.** `/walls/info/info.txt` says whether the home is the folder's own or shared with the owner's other folders. One line; a unit test.
7. **`walls permissions`.** A row on the first screen: "Box home     shared with your other folders" or "this folder's own". Switching to an own home tightens and is not asked for, but says what follows (Claude Code has to be installed and logged in again for this folder). Switching back weakens and is asked for first. The own home is kept when switching back.
8. **Taking a home away.** Never by itself. `walls config walled --drop` takes it off the record as for other entries; deleting the files is a command of its own that names the folder and its size and asks, and refuses while a box or a job of the folder is live.
9. **Real runs** (`test/cluster/ownhome.py`, on a compute node, with a `WALLS_HOME` of the test's own): two folders, one with an own home. A file, a `.bashrc` line and a program in `~/.local/bin` written by a box of one are not there in a box of the other, in either direction. A job from the own-home box sees that home. Claude Code installed into the own home through the relay with the `claude` preset. The first start of a box in a folder whose home does not exist yet. Results in `TESTED.md`.
10. **The guide, the settings page, the changelog, the open items.** The two open items named at the top are rewritten to say what an own home closes and what stays.

## What stays open with it

- Boxes of one folder share their home.
- Folders the owner mounts read and write into two folders are shared between them.
- Disk use: one Claude Code installation per own home.
- A configuration with the new setting is refused by earlier walls versions, as with every new key.

## Size

Steps 1 to 3 and 5 are the core and belong in one change, with step 9's two-folder run. Steps 4, 6 and 7 are small once the core is there. Step 8 can follow. About as large as making the network a folder's own was.
