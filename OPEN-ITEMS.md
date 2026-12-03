# Open items

Things that are untested or unresolved in `walls`. Remove an item once it has been checked or fixed.

## Untested

- **Real container launch.** Apptainer was not available where `walls` was written. Only the unit tests (`pytest test/`) and `walls --dry-run` have been run. Check on the cluster:
  ```bash
  pip install git+https://github.com/munch-group/walls
  walls setup && walls doctor
  cd /faststorage/project/<something> && walls --dry-run && walls
  ```
- **The `/walls/bashrc` mount point.** The generated rcfile is bound read-only at `/walls/bashrc`, which assumes Apptainer can create that path inside the image. Most installations allow this, but it is the most likely thing to fail. The fallback is to put the rcfile in the box's private `/tmp`, which is `<work_root>/<box>/tmp` on the host.
- **`walls setup` / `walls claude install`.** These run the official installer (`curl -fsSL https://claude.ai/install.sh | bash`) inside a box. Untested.
- **Host PATH mounts (`path.mount_host_path`).** Programs built against a newer glibc than the image's will not run in the box.
- **Python 3.9/3.10.** Tests ran on Python 3.13 only. The source parses as Python 3.9 syntax, but it has not been run on 3.9 or 3.10.

## Open points

- **conda dependency on `tomli`.** `conda-build/meta.yaml` drops the `python_version<'3.11'` marker from pyproject dependencies, so the conda package always requires `tomli`. That is harmless but unnecessary on Python 3.11 and later.
- **`docs/pages/overview.ipynb`** is still the template notebook and should be rewritten for walls.
- **Module name.** The setup and doctor logic is in `src/walls/provision.py` (the plan said `setup.py`); renamed to avoid confusion with packaging files.
- **Not published.** `walls` is not yet released to PyPI or the munch-group conda channel, and nobody has checked that the PyPI name `walls` is free.
