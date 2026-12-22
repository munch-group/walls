"""The table of settings (walls.settings) against the defaults and the checks."""

from __future__ import annotations

from pathlib import Path

import re

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import settings as S
from walls.cli import walls


def test_every_setting_has_an_entry_and_every_entry_a_setting() -> None:
    S.check(C.known_keys())
    for key, s in S.SETTINGS.items():
        assert s.label and not s.label.endswith(".") and s.group in S.GROUPS, key
        assert S.kind(key) in ("bool", "choice", "number", "list", "text")
    assert sum(len(keys) for _g, _t, keys in S.by_group()) == len(C.known_keys())


def test_the_choices_are_the_ones_the_check_takes() -> None:
    for key, words in C.CHOICES.items():
        section, name = C.split_key(key)
        for word in words:
            C.validate_table({section: {name: word}}, "test")
        said = ", ".join(repr(w) for w in words[:-1]) + f" or {words[-1]!r}"
        with pytest.raises(C.ConfigError, match=re.escape(f"must be {said}")):
            C.validate_table({section: {name: "something"}}, "test")
        assert S.kind(key) == "choice" and C.default_of(key) in words


def test_the_kinds_come_from_the_defaults() -> None:
    assert S.kind("slurm.enabled") == "bool" and S.kind("slurm.max_jobs") == "number"
    assert S.kind("slurm.user_max_jobs") == "number" and S.kind("mounts.rw") == "list"
    assert S.kind("slurm.max_time") == "text" and not S.global_only("network.allow") and S.global_only("paths.home") and not S.global_only("mounts.rw")


def test_what_weakens_the_wall() -> None:
    L = S.loosens
    assert L("apptainer.network", "relay", "host") and L("apptainer.network", "none", "relay")
    assert L("apptainer.network", "host", "relay") is None and L("apptainer.network", "relay", "none") is None
    assert L("network.allow", ["a:443"], ["a:443", "b:443"]) and L("network.allow", ["a:443", "b:443"], ["a:443"]) is None
    assert L("mounts.rw", [], ["/x"]) and L("mounts.rw", ["/x"], []) is None
    assert L("path.exclude", ["/bin", "/sbin"], ["/bin"]) and L("path.exclude", ["/bin"], ["/bin", "/x"]) is None
    assert L("slurm.enabled", False, True) and L("slurm.enabled", True, False) is None
    assert L("apptainer.private_pid", True, False) and L("apptainer.private_pid", False, True) is None
    assert L("slurm.max_jobs", 4, 8) and L("slurm.max_jobs", 8, 4) is None
    assert L("slurm.max_time", "00:15:00", "1-00:00:00") and L("slurm.max_time", "01:00:00", "00:30:00") is None
    assert L("slurm.max_mem", "1G", "2000M") and L("slurm.max_mem", "2G", "1000M") is None
    assert L("slurm.user_max_jobs", 4, "auto") and L("slurm.user_max_jobs", "auto", 2)      # not measurable: counts
    assert L("shell.prompt", "host", "x") is None and L("slurm.max_jobs", 4, 4) is None
    # a setting without a rule counts with every change
    assert S.SETTINGS["apptainer.binary"].loosens is None and L("apptainer.binary", "auto", "/x/apptainer")
    # what switches a check of walls off is not for the menu
    for key in ("install.allow_writable",
                "push.allow_old_git", "apptainer.extra_args", "apptainer.binary", "apptainer.private_pid",
                "paths.home", "paths.work", "paths.images", "shell.prompt", "slurm.bin_dir",
                "image.source"):
        assert not S.SETTINGS[key].menu, key
    assert S.SETTINGS["slurm.enabled"].menu and S.SETTINGS["network.allow"].menu and S.SETTINGS["shell.env_pass"].menu


def test_the_help_of_walls_config_lists_every_key() -> None:
    out = CliRunner().invoke(walls, ["config", "--help"]).output
    for key in C.known_keys():
        assert key in out, key
    assert "Network:" in out and "(host or none or relay)" in out and "--global" in out


def test_the_settings_page_is_the_one_the_table_gives() -> None:
    page = Path(__file__).parent.parent / "docs/pages/settings.qmd"
    assert page.read_text() == S.page() + "\n", "run: pixi run python scripts/docs-settings.py"
    for key in C.known_keys():
        assert f"| `{key}` |" in S.page()
