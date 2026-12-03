# Open items

Things that are untested or unresolved in `walls`. Remove an item once it has been checked or fixed.

## Untested

- **Interactive box and `walls setup`.** On the cluster (Apptainer 1.5.5, `universal-linux` image) these work: `walls doctor`, `walls --dry-run`, `walls claude install`, and a non-interactive launch (`walls --host-path -- true`), which also shows that the `/walls/bashrc` mount point works there. Still unchecked by the tests or by hand in this repo: a full `walls setup` from nothing, and an interactive session with the prompt, aliases and `claude` running in it.
- **glibc check against an older image.** The launch warning and the `walls doctor` list were only run for real against an image whose glibc (2.39) is newer than the host's (2.34), where there is nothing to report. The case with an older image is covered by unit tests and by faking the remembered image version, not by a real older image.
- **glibc launch warning on hosts with backported symbols.** The launch warning compares the host's glibc version with the image's. RHEL 9 reports 2.34 but some of its programs (`/usr/bin/cc`) ask for `GLIBC_2.35` symbols, so on such a host the launch warning can stay silent for an image with exactly the host's version. `walls doctor` reads each program and is not affected.
- **Shared libraries of host PATH programs.** Only glibc is checked. A host program can also fail in the box because a library it needs is outside the mounted folders.
- **Python 3.9/3.10.** Tests ran on Python 3.13 only. The source parses as Python 3.9 syntax, but it has not been run on 3.9 or 3.10.

## Open points

- **Interactive session in a box with its own process namespace.** This is now the default (`apptainer.private_pid`, `--pid --ipc`). On a cluster compute node a box started this way saw 4 processes instead of about 5300. On the front end no box is started, because files are mounted over `/proc/cpuinfo` and `/proc/stat` there and the kernel then refuses a new `/proc` mount. An interactive Claude session in such a box on a compute node has not been tried, and neither have `walls setup` and `walls claude install` there.
- **No equally safe box on the cluster front end.** The alternatives were tried there and rejected: `--pid --ipc --no-mount proc` hides the host's processes, but Claude Code does not start without `/proc` ("Can't access working directory /work"), and `/dev/stdout`, bash `<(...)`, `ps` and `free` break. Binding the host's `/proc` into a private process namespace stops signalling but still shows all host processes, and process numbers no longer match (`ps -p $$` and `pkill` fail). The overmount is in every session of the user, including `systemd --user`, so there is no clean mount namespace to start from.
- **The network namespace is shared.** Services on the host's `localhost` are reachable from a box.
- **`--userns` on a setuid Apptainer install.** walls passes `--userns` at every start. The escape it guards against (reading `/proc/<pid>/root` of a host process from a box started in setuid mode) was reasoned from the kernel's access check, not reproduced: the cluster has no setuid Apptainer.

- **Placeholder author.** `pyproject.toml` still has `Your Name <your@email.com>` as the author.

- **conda dependency on `tomli`.** `conda-build/meta.yaml` drops the `python_version<'3.11'` marker from pyproject dependencies, so the conda package always requires `tomli`. That is harmless but unnecessary on Python 3.11 and later.
- **`docs/pages/overview.ipynb`** is still the template notebook and should be rewritten for walls.
- **Module name.** The setup and doctor logic is in `src/walls/provision.py` (the plan said `setup.py`); renamed to avoid confusion with packaging files.
- **Not published.** `walls` is not yet released to PyPI or the munch-group conda channel, and nobody has checked that the PyPI name `walls` is free.
