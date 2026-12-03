"""Tests for walls: config handling, command building and the CLI."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls.cli import walls
from walls.launch import RCFILE_IN_BOX, LaunchError, _shadows_home, box_names, build_command
from walls.shellenv import dedup_nested, host_path_mounts, parse_aliases, render_rcfile


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An isolated HOME and XDG_CONFIG_HOME with a project folder."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return {"home": Path(os.path.realpath(home)), "proj": Path(os.path.realpath(proj)),
            "tmp": Path(os.path.realpath(tmp_path))}


def _build(cfg, cwd, home, **kw):
    kw.setdefault("apptainer", "apptainer")
    kw.setdefault("user", "u")
    kw.setdefault("aliases", [])
    environ = kw.pop("environ", {"HOME": str(home), "PATH": "/usr/bin:/bin"})
    return build_command(cfg, cwd, environ=environ, **kw)


def _binds(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def test_merge_order_and_list_concatenation(env):
    raw = {
        "mounts": {"ro": ["/a"]},
        "shell": {"import_aliases": True},
        "folders": {str(env["proj"]): {"mounts": {"ro": ["/b", "/a"]},
                                       "shell": {"import_aliases": False}}},
    }
    glob = C.effective(raw)
    assert glob["mounts"]["ro"] == ["/a"]
    assert glob["shell"]["import_aliases"] is True
    fold = C.effective(raw, env["proj"])
    assert fold["mounts"]["ro"] == ["/a", "/b"]
    assert fold["shell"]["import_aliases"] is False
    # defaults untouched
    assert C.DEFAULTS["mounts"]["ro"] == []


def test_folder_lookup_uses_realpath(env, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(env["proj"])
    raw = {}
    C.set_value(raw, "path.mount_host_path", True, str(link))
    assert list(raw["folders"]) == [str(env["proj"])]
    assert C.effective(raw, env["proj"])["path"]["mount_host_path"] is True


def test_set_unset_roundtrip_through_file(env):
    raw = {}
    C.set_value(raw, "shell.import_aliases", C.parse_value("shell.import_aliases", ["yes"]))
    C.add_values(raw, "mounts.ro", ["/x", "/y"], str(env["proj"]))
    C.save_raw(raw)
    back = C.load_raw()
    assert back == raw
    assert C.unset_value(back, "shell.import_aliases") is True
    assert C.unset_value(back, "shell.import_aliases") is False
    assert C.remove_values(back, "mounts.ro", ["/x"], str(env["proj"])) == 1
    C.unset_value(back, "mounts.ro", str(env["proj"]))
    assert "folders" not in back or not back["folders"]


@pytest.mark.parametrize("key,values,err", [
    ("nope.key", ["1"], "unknown key"),
    ("shell.import_aliases", ["maybe"], "boolean"),
    ("shell.prompt", ["a", "b"], "exactly one"),
])
def test_parse_value_errors(key, values, err):
    with pytest.raises(C.ConfigError, match=err):
        C.parse_value(key, values)


def test_global_only_keys_rejected_per_folder(env):
    with pytest.raises(C.ConfigError, match="globally"):
        C.set_value({}, "paths.claude_home", "/x", str(env["proj"]))
    with pytest.raises(C.ConfigError, match="globally"):
        C.validate_table({"folders": {"/p": {"paths": {"claude_home": "/x"}}}}, "t")


def test_invalid_file_types_rejected(env):
    with pytest.raises(C.ConfigError, match="must be of type"):
        C.validate_table({"shell": {"import_aliases": "yes"}}, "t")
    with pytest.raises(C.ConfigError, match="unknown section"):
        C.validate_table({"bogus": {}}, "t")


# --------------------------------------------------------------------------
# shell environment
# --------------------------------------------------------------------------

def test_parse_aliases_keeps_only_wellformed():
    text = "\n".join([
        "alias ll='ls -l'",
        "alias q='echo '\\''hi'\\'''",
        "bash: no job control in this shell",
        "alias broken='unterminated",
        "alias x=y",
    ])
    assert parse_aliases(text) == ["alias ll='ls -l'", "alias q='echo '\\''hi'\\'''"]


def test_host_path_mounts(tmp_path):
    home = tmp_path / "home"
    conda = tmp_path / "opt" / "conda"
    env_bin = conda / "envs" / "x" / "bin"
    homebin = home / "bin"
    cwd = tmp_path / "proj"
    cwdbin = cwd / "bin"
    other = tmp_path / "tools" / "scripts"
    for d in (conda / "bin", env_bin, homebin, cwdbin, other):
        d.mkdir(parents=True)
    path = os.pathsep.join(map(str, [
        env_bin, conda / "bin", "/usr/bin", homebin, cwdbin, other, "/does/not/exist", "relative",
        env_bin,
    ]))
    mounts, entries = host_path_mounts(path, ["/usr/*", "/bin"], str(cwd), never_prefix=[str(home)])
    r = os.path.realpath
    # env prefix is nested in the conda prefix and is dropped
    assert mounts == [r(conda), r(homebin), r(other)]
    assert entries == [r(env_bin), r(conda / "bin"), r(homebin), r(other)]


def test_host_path_never_widens_to_top_level(tmp_path):
    mounts, _ = host_path_mounts("/opt/bin:/usr/local/bin", ["/usr/*"], str(tmp_path))
    assert mounts == (["/opt/bin"] if os.path.isdir("/opt/bin") else [])
    assert host_path_mounts("/bin", [], str(tmp_path))[0] == ["/bin"]


def test_dedup_nested():
    assert dedup_nested(["/a/b", "/a", "/c", "/a/b/c", "/ab"]) == ["/a", "/c", "/ab"]


def test_rcfile_contents():
    rc = render_rcfile("proj", "[$BOX] ", ["/opt/x/bin"], ["alias ll='ls -l'"])
    assert ". ~/.bashrc" in rc
    assert "export BOX=proj" in rc
    assert "PS1='[$BOX] '" in rc
    assert 'export PATH="$PATH":/opt/x/bin' in rc
    assert rc.rstrip().endswith("alias ll='ls -l'")


# --------------------------------------------------------------------------
# launch
# --------------------------------------------------------------------------

def test_build_command_basic(env):
    cfg = C.effective({})
    L = _build(cfg, env["proj"], env["home"])
    a = L.argv
    assert a[:2] == ["apptainer", "exec"]
    for flag in ("--contain", "--cleanenv", "--writable-tmpfs"):
        assert flag in a
    assert a[a.index("--no-mount") + 1] == "bind-paths,hostfs"
    assert a[a.index("--home") + 1] == f"{env['home'] / 'claude-home'}:/home/u"
    binds = _binds(a)
    assert f"{env['proj']}:/work" in binds
    assert f"{L.rcfile}:{RCFILE_IN_BOX}:ro" in binds
    assert a[-4:] == ["bash", "--rcfile", RCFILE_IN_BOX, "-i"]
    assert L.workdir.parent == env["home"] / "claude-work"
    assert L.box == "proj"


def test_build_command_runs_command(env):
    L = _build(C.effective({}), env["proj"], env["home"], command=["claude", "--resume"])
    assert L.argv[-2:] == ["claude", "--resume"]
    assert L.argv[-6:-3] == ["bash", "-c", f'. {RCFILE_IN_BOX}; exec "$@"']


def test_box_names_differ_for_same_basename(tmp_path):
    a, b = tmp_path / "x" / "analysis", tmp_path / "y" / "analysis"
    assert box_names(a)[0] == box_names(b)[0] == "analysis"
    assert box_names(a)[1] != box_names(b)[1]


def test_extra_mounts_order_and_modes(env):
    t = env["tmp"]
    ref, sub = t / "ref", t / "ref" / "sub"
    sub.mkdir(parents=True)
    cfg = C.effective({"mounts": {"ro": [str(sub)]}})
    L = _build(cfg, env["proj"], env["home"], extra_ro=[str(ref)], extra_rw=[str(sub)])
    binds = _binds(L.argv)
    # parent before child; rw wins for the same path
    assert binds.index(f"{ref}:{ref}:ro") < binds.index(f"{sub}:{sub}:rw")
    assert f"{sub}:{sub}:ro" not in binds


def test_env_pass_only_set_vars(env):
    cfg = C.effective({})
    L = _build(cfg, env["proj"], env["home"],
               environ={"HOME": str(env["home"]), "TERM": "xterm", "SECRET": "s"})
    envs = [L.argv[i + 1] for i, x in enumerate(L.argv) if x == "--env"]
    assert "TERM=xterm" in envs
    assert not any(e.startswith(("SECRET", "LANG=")) for e in envs)


@pytest.mark.parametrize("which", ["home", "root", "home_parent"])
def test_refuses_dangerous_cwd(env, which):
    cwd = {"home": env["home"], "root": Path("/"), "home_parent": env["home"].parent}[which]
    with pytest.raises(LaunchError, match="refusing"):
        _build(C.effective({}), cwd, env["home"])


def test_refuses_cwd_containing_walls_dirs(env):
    cfg = C.effective({"paths": {"claude_home": str(env["proj"] / "ch")}})
    with pytest.raises(LaunchError, match="relies on"):
        _build(cfg, env["proj"], env["home"])


def test_refuses_rw_home(env):
    with pytest.raises(LaunchError, match="home folder"):
        _build(C.effective({}), env["proj"], env["home"], extra_rw=[str(env["home"])])


def test_host_path_in_command(env):
    t = env["tmp"]
    conda_bin = t / "conda" / "bin"
    conda_bin.mkdir(parents=True)
    cfg = C.effective({"path": {"mount_host_path": True}})
    environ = {"HOME": str(env["home"]), "PATH": f"{conda_bin}:/usr/bin:/bin"}
    L = _build(cfg, env["proj"], env["home"], environ=environ)
    assert f"{t / 'conda'}:{t / 'conda'}:ro" in _binds(L.argv)
    assert L.path_mounts == [str(t / "conda")]
    assert str(conda_bin) in L.rcfile_text


def test_shadows_home(tmp_path):
    """Binds must not cover the box home or hide what is in the claude home."""
    ch = tmp_path / "ch"
    (ch / ".local" / "bin").mkdir(parents=True)
    assert "would hide" in _shadows_home(Path("/home/u/.local"), "/home/u", ch)
    assert "would cover" in _shadows_home(Path("/home"), "/home/u", ch)
    assert _shadows_home(Path("/home/u/miniforge3"), "/home/u", ch) is None
    assert _shadows_home(Path("/opt/x"), "/home/u", ch) is None


def test_aliases_in_rcfile_only_when_enabled(env):
    al = ["alias ll='ls -l'"]
    off = _build(C.effective({}), env["proj"], env["home"], aliases=al)
    assert "alias ll" not in off.rcfile_text
    on = _build(C.effective({"shell": {"import_aliases": True}}), env["proj"], env["home"], aliases=al)
    assert "alias ll='ls -l'" in on.rcfile_text


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def test_cli_config_and_dry_run(env, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(env["proj"])
    r = runner.invoke(walls, ["config", "set", "shell.import_aliases", "true", "--folder"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(walls, ["config", "show", "--folder"])
    assert "import_aliases = true" in r.output
    r = runner.invoke(walls, ["config", "get", "shell.import_aliases"])
    assert r.output.strip() == "true"
    monkeypatch.chdir(env["tmp"] / "shared")
    r = runner.invoke(walls, ["config", "get", "shell.import_aliases"])
    assert r.output.strip() == "false"
    monkeypatch.chdir(env["proj"])
    r = runner.invoke(walls, ["--no-aliases", "--dry-run", "--", "claude", "-c"])
    assert r.exit_code == 0, r.output
    assert "apptainer exec" in r.output
    assert r.output.rstrip().endswith("walls claude -c")


def test_cli_default_runs_with_positional_dirs(env, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(env["proj"])
    ref = env["tmp"] / "ref"
    ref.mkdir()
    r = runner.invoke(walls, [str(ref), "--dry-run"])
    assert r.exit_code == 0, r.output
    assert f"{ref}:{ref}:ro" in r.output


def test_cli_refuses_home(env, monkeypatch):
    monkeypatch.chdir(env["home"])
    r = CliRunner().invoke(walls, ["--dry-run"])
    assert r.exit_code != 0
    assert "home folder" in r.output


def test_cli_mistyped_subcommand(env, monkeypatch):
    monkeypatch.chdir(env["proj"])
    r = CliRunner().invoke(walls, ["confg"])
    assert r.exit_code != 0
    assert "No such command" in r.output


def test_cli_help_lists_subcommands():
    r = CliRunner().invoke(walls, ["--help"])
    for sub in ("run", "setup", "image", "config", "claude", "doctor"):
        assert sub in r.output
