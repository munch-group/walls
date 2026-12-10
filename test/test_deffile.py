"""Tests of what `walls image build` does with a definition file (plan step C6)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import deffile as D
from walls import images as I
from walls import walled as W
from walls.cli import walls

PLAIN = "Bootstrap: docker\nFrom: ubuntu:24.04\n\n%post\n    apt-get update\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    home, proj, mine = tmp_path / "home", tmp_path / "proj", tmp_path / "mine"
    for d in (home, proj, mine):
        d.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(mine)
    W.add(proj, "folder")
    built = []
    monkeypatch.setattr(I, "find_apptainer", lambda cfg: "/usr/bin/apptainer")

    def run(cmd):
        built.append((cmd, Path(cmd[-1]).read_text()))
        return 0

    monkeypatch.setattr(I, "run", run)
    return {"home": home, "proj": proj, "mine": mine, "tmp": tmp_path, "built": built}


def build(*args, input=None):
    return CliRunner().invoke(walls, ["image", "build", "--name", "new", *map(str, args)], input=input)


# --- reading -------------------------------------------------------------------

def test_stages_headers_and_sections_are_found_without_regard_to_case():
    stages = D.parse("BOOTSTRAP: docker\nFrom: a\nfrom: b\n%POST\n  x: y\n%Files from build\n /a /b\n"
                     "Bootstrap: localimage\nFrom: /x.sif\n%setup\n touch /x\n")
    assert len(stages) == 2
    assert stages[0].get("bootstrap") == "docker" and stages[0].get("from") == "b"      # the later one counts
    assert [(n, a) for n, a, _, _ in stages[0].sections] == [("post", ""), ("files", "from build")]
    assert stages[1].get("bootstrap") == "localimage" and stages[1].sections[0][0] == "setup"


def test_a_file_that_is_not_a_definition_is_refused(env):
    image = env["mine"] / "x.sif"
    image.write_bytes(b"\x7fELF\0\0binary")
    for path, text in ((image, None), (env["mine"] / "notes.txt", "just some text\n"),
                       (env["mine"] / "nohead.def", "%post\n echo x\n"), (env["mine"] / "folder", None)):
        if text is not None:
            path.write_text(text)
        elif not path.exists():
            path.mkdir()
        with pytest.raises(D.DefinitionError):
            D.read(path)
    assert not env["built"]


def test_control_characters_are_made_visible():
    assert D.visible("a\x1b[2Kb\rc\n\td") == "a\\x1b[2Kb\\x0dc\n\td"


# --- a definition file a box wrote ---------------------------------------------------

def test_a_definition_in_a_walled_folder_is_refused_without_the_flag(env):
    (env["proj"] / "env.def").write_text(PLAIN)
    r = build(env["proj"] / "env.def")
    assert r.exit_code != 0 and "a folder a box can write to" in r.output and "--allow-box-file" in r.output
    assert not env["built"]


def test_with_the_flag_the_file_is_shown_and_built_only_after_a_yes(env):
    (env["proj"] / "env.def").write_text(PLAIN + "    echo \x1b[8mhidden\n")
    r = build(env["proj"] / "env.def", "--allow-box-file", input="n\n")
    assert r.exit_code != 0 and "apt-get update" in r.output and "\\x1b[8mhidden" in r.output
    assert "\x1b" not in r.output and "running a program the box wrote" in r.output and not env["built"]
    r = build(env["proj"] / "env.def", "--allow-box-file", input="y\n")
    assert r.exit_code == 0, r.output
    cmd, text = env["built"][0]
    assert text == PLAIN + "    echo \x1b[8mhidden\n"
    assert cmd[-1].startswith(str(env["home"] / ".walls" / "build"))      # built from walls' own copy
    assert not list((env["home"] / ".walls" / "build").iterdir())         # which is removed afterwards


@pytest.mark.parametrize("text,named", [
    ("Bootstrap: localimage\nFrom: /home/u/.ssh\n", "Bootstrap: localimage"),
    ("BOOTSTRAP: LocalImage\nFROM: ~/.ssh\n", "Bootstrap: LocalImage"),
    ("Bootstrap: docker\nBootstrap: localimage\nFrom: x\n", "Bootstrap: localimage"),
    ("Bootstrap: docker\nFrom: ./rootfs\n", "names a path on this machine"),
    ("Bootstrap: docker\nFrom: {{ base }}\n", "template variable"),
    (PLAIN + "%setup\n cp ~/.ssh/id_rsa ${APPTAINER_ROOTFS}/\n", "%setup"),
    (PLAIN + "%SETUP\n x\n", "%setup"),
    (PLAIN + "%pre\n x\n", "%pre"),
    (PLAIN + "%files\n /home/u/.ssh /keys\n", "%files"),
    (PLAIN + "%appfiles app\n /home/u/.ssh /keys\n", "%appfiles"),
    (PLAIN + "\nBootstrap: docker\nFrom: alpine\n%Files\n /etc/passwd /p\n", "stage 2"),
    (PLAIN + "\nBootstrap: scratch\n%post\n x\n", "stage 2"),
])
def test_parts_that_reach_the_host_are_refused_even_with_the_flag(env, text, named):
    (env["proj"] / "env.def").write_text(text)
    r = build(env["proj"] / "env.def", "--allow-box-file", input="y\n")
    assert r.exit_code != 0 and named in r.output, r.output
    assert not env["built"]


def test_a_definition_reached_through_the_users_link_into_a_walled_folder_counts_as_the_boxs(env):
    (env["proj"] / "env.def").write_text(PLAIN)
    (env["mine"] / "env.def").symlink_to(env["proj"] / "env.def")
    r = build(env["mine"] / "env.def")
    assert r.exit_code != 0 and "a folder a box can write to" in r.output and not env["built"]


# --- the user's own definition file -----------------------------------------------------

def test_an_own_definition_with_sources_outside_is_built_as_before(env):
    (env["mine"] / "environment.yml").write_text("x")
    (env["mine"] / "my.def").write_text(PLAIN + "%files\n environment.yml /opt/env.yml\n%setup\n true\n")
    r = build("my.def")
    assert r.exit_code == 0, r.output
    assert len(env["built"]) == 1 and "%setup" in env["built"][0][1]


@pytest.mark.parametrize("line", ["%files\n {proj}/environment.yml /opt/e.yml\n", "%files\n linked.yml /opt/e.yml\n",
                                  "%appfiles a\n {proj}/data /d\n", "%files\n {proj}/*.yml /opt/\n"])
def test_an_own_definition_that_copies_from_a_walled_folder_is_refused_until_allowed(env, line):
    (env["proj"] / "environment.yml").write_text("x")
    (env["mine"] / "linked.yml").symlink_to(env["proj"] / "environment.yml")
    (env["mine"] / "my.def").write_text(PLAIN + line.format(proj=env["proj"]))
    r = build("my.def")
    assert r.exit_code != 0 and "places a box can write" in r.output and "--allow-box-sources" in r.output
    assert not env["built"]
    assert build("my.def", "--allow-box-sources").exit_code == 0 and len(env["built"]) == 1


def test_a_local_image_to_start_from_in_a_walled_folder_is_refused_until_allowed(env):
    (env["mine"] / "my.def").write_text(f"Bootstrap: localimage\nFrom: {env['proj']}/base.sif\n")
    r = build("my.def")
    assert r.exit_code != 0 and "From (localimage)" in r.output and not env["built"]


def test_files_copied_from_another_stage_are_not_host_files(env):
    (env["mine"] / "my.def").write_text(PLAIN + f"\nBootstrap: docker\nFrom: alpine\n%files from build\n {env['proj']}/x /x\n")
    assert build("my.def").exit_code == 0


def test_a_folder_never_walled_is_not_treated_as_a_boxs_just_for_being_the_current_one(env):
    (env["mine"] / "my.def").write_text(PLAIN)
    assert build("my.def").exit_code == 0 and len(env["built"]) == 1
