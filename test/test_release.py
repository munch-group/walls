"""The scripts that raise the version and check a release (``scripts/``)."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def bump(tmp_path: Path, version: str, *flags: str) -> str:
    """The version `bump_version.py` makes of *version*; what it says when it refuses."""
    project = tmp_path / "pyproject.toml"
    project.write_text(f'[project]\nversion = "{version}"\n')
    done = subprocess.run([sys.executable, str(SCRIPTS / "bump_version.py"), *flags], cwd=tmp_path,
                          capture_output=True, text=True)
    if done.returncode:
        assert version in project.read_text() and "Traceback" not in done.stderr
        return done.stdout + done.stderr
    return project.read_text().split('"')[1]


@pytest.mark.parametrize("version, flags, expected", [
    ("0.5.0", ["--patch"], "0.5.1"), ("0.5.3", ["--minor"], "0.6.0"), ("0.6.2", ["--major"], "1.0.0"),
    ("0.6.2", ["--major", "--pre"], "1.0.0.rc1"), ("1.0.0.rc1", ["--pre"], "1.0.0.rc2"),
    ("1.0.0.rc2", ["--release"], "1.0.0")])
def test_the_way_to_a_release_through_candidates(tmp_path: Path, version: str, flags: list, expected: str) -> None:
    assert bump(tmp_path, version, *flags) == expected


def test_what_is_no_step_forward_is_refused(tmp_path: Path) -> None:
    assert "not a release candidate" in bump(tmp_path, "1.0.0", "--release")
    assert "would count as older" in bump(tmp_path, "1.0.0", "--pre")


@pytest.fixture
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_release", SCRIPTS / "check_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_release_has_notes_and_the_tag_of_its_version(check: ModuleType) -> None:
    log = "# Changelog\n\n## 1.0.0 (2027-01-20)\n\n- Stable.\n\n## 0.6.0 (2027-01-02)\n\n## 0.5.0\n\n- Old.\n"
    assert check.problems("1.0.0", log) == [] == check.problems("1.0.0", log, "v1.0.0")
    assert check.problems("1.0.0.rc1", log, "v1.0.0.rc1") == []
    assert "the tag is v1.0.1" in check.problems("1.0.0", log, "v1.0.1")[0]
    assert "no notes" in check.problems("0.6.0", log)[0] and "no notes" in check.problems("1.0", log)[0]
    assert "Unreleased" in check.problems("1.0.0", "## Unreleased\n\n- New.\n\n" + log)[0]


GH = """#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  *commits/main*) echo "$MAIN" ;;
  *git/ref/tags*) [ -n "$TAGGED" ] ;;
  "run list"*) echo 7 ;;
  "run watch"*) [ -z "$RED" ] ;;
esac
"""


def test_only_what_is_pushed_and_tested_is_released(tmp_path: Path) -> None:
    repo, tools, log = tmp_path / "repo", tmp_path / "tools", tmp_path / "log"
    (repo / "scripts").mkdir(parents=True)
    tools.mkdir()
    (tools / "gh").write_text(GH)
    (tools / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    for tool in tools.iterdir():
        tool.chmod(0o755)
    for name in ("check_release.py", "github-release.sh"):
        shutil.copy(SCRIPTS / name, repo / "scripts")

    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.org", *args], cwd=repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def version(text: str) -> str:
        (repo / "pyproject.toml").write_text(
            f'version = "{text}"\n[project.urls]\nRepository = "https://github.com/lab/tool"\n')
        (repo / "CHANGELOG.md").write_text(f"## {text}\n\n- New.\n")
        git("add", ".")
        git("commit", "--quiet", "-m", text)
        return git("rev-parse", "HEAD")

    def release(**env: str) -> subprocess.CompletedProcess:
        log.write_text("")
        return subprocess.run(["bash", "scripts/github-release.sh"], cwd=repo, capture_output=True, text=True,
                              env={"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(tmp_path), "LOG": str(log), **env})

    git("init", "--quiet")
    at = version("1.0.0")
    for env, why in (({"MAIN": "f" * 40}, "Push first"), ({"MAIN": at, "TAGGED": "1"}, "on GitHub already"),
                     ({"MAIN": at, "RED": "1"}, "tests did not pass")):
        done = release(**env)
        assert done.returncode == 1 and why in done.stderr, done.stderr
        assert "release create" not in log.read_text()
    done = release(MAIN=at)
    assert done.returncode == 0 and "Released version v1.0.0" in done.stdout, done.stderr
    assert f"release create v1.0.0 --repo munch-group/tool --target {at} --latest " in log.read_text()
    at = version("1.1.0.rc1")
    assert release(MAIN=at).returncode == 0 and "--prerelease --latest=false" in log.read_text()
    (repo / "CHANGELOG.md").write_text("changed\n\n## 1.1.0\n\n- x\n")
    assert "not committed" in release(MAIN=at).stderr


@pytest.mark.parametrize("record, more, expected", [
    (None, {}, "GIT PUSH"),                                                      # no walls on this machine
    ("nothing recorded yet", {}, "GIT PUSH"),
    ("walled folder     {repo}x", {}, "GIT PUSH"),                               # a name that only begins alike
    ("walled folder     /else\\nwalled folder     {repo}", {}, "WALLS push topic"),
    ("read-write mount  {above}", {}, "WALLS push topic"),
    ("", {"BROKEN": "1"}, "WALLS push topic"),                                   # walls cannot say
    ("walled folder     {repo}", {"WALLS_BOX": "1"}, "outside the box")])
def test_a_walled_folder_is_pushed_with_walls(tmp_path: Path, record: str, more: dict, expected: str) -> None:
    repo, tools = tmp_path / "a repo", tmp_path / "tools"
    tools.mkdir()
    subprocess.run(["git", "init", "--quiet", "-b", "topic", str(repo)], check=True)
    git = shutil.which("git")
    (tools / "git").write_text(f'#!/bin/sh\n[ "$1" = push ] && echo GIT PUSH || exec "{git}" "$@"\n')
    if record is not None:
        said = record.format(repo=repo.resolve(), above=tmp_path.resolve())
        (tools / "walls").write_text("#!/bin/sh\n[ \"$1\" = config ] || { echo \"WALLS $*\"; exit; }\n"
                                     f"[ -z \"$BROKEN\" ] || exit 1\nprintf '{said}\\n'\n")
    for tool in tools.iterdir():
        tool.chmod(0o755)
    done = subprocess.run(["bash", str(SCRIPTS / "push.sh"), "--yes"], cwd=repo, capture_output=True, text=True,
                          env={"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(tmp_path), **more})
    assert expected in done.stdout + done.stderr and (done.returncode == 0) is ("WALLS_BOX" not in more), done.stderr
    assert ("GIT PUSH" in done.stdout) is (expected == "GIT PUSH")
