"""Tests for walls: config handling, command building and the CLI."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls.cli import walls
from walls.launch import RCFILE_IN_BOX, LaunchError, _shadows_home, box_names, build_command
from walls.shellenv import color_aliases, dedup_nested, host_path_mounts, parse_aliases, render_rcfile


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An isolated HOME (and so an isolated ~/.walls) with a project folder."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("WALLS_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
    return {"home": Path(os.path.realpath(home)), "proj": Path(os.path.realpath(proj)),
            "tmp": Path(os.path.realpath(tmp_path))}


def _build(cfg, cwd, home, **kw):
    kw.setdefault("apptainer", "apptainer")
    kw.setdefault("user", "u")
    kw.setdefault("aliases", [])
    kw.setdefault("host_prompt", r"\u@\h \w: ")
    environ = kw.pop("environ", {"HOME": str(home), "PATH": "/usr/bin:/bin"})
    return build_command(cfg, cwd, environ=environ, **kw)


def _at_work(raw=None):
    """Effective settings with the walled folder mounted at ``/work``.

    The project folder of the `env` fixture is under pytest's temporary
    folder, usually in ``/tmp``.  The default (``mounts.workdir = host``)
    refuses a folder there, so tests of other things mount it at ``/work``.
    """
    raw = dict(raw or {})
    raw["mounts"] = {**raw.get("mounts", {}), "workdir": "/work"}
    return C.effective(raw)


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
        C.set_value({}, "paths.home", "/x", str(env["proj"]))
    with pytest.raises(C.ConfigError, match="globally"):
        C.validate_table({"folders": {"/p": {"paths": {"home": "/x"}}}}, "t")


def test_invalid_file_types_rejected(env):
    with pytest.raises(C.ConfigError, match="must be of type"):
        C.validate_table({"shell": {"import_aliases": "yes"}}, "t")
    with pytest.raises(C.ConfigError, match="unknown section"):
        C.validate_table({"bogus": {}}, "t")


def test_a_file_of_a_newer_walls_is_named_as_one(env, monkeypatch):
    path = C.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('format = 2\n[bogus]\nx = 1\n')
    with pytest.raises(C.ConfigError, match=r"newer walls \(format 2; .* up to 1\)\. Upgrade walls"):
        C.load_raw()
    out = CliRunner().invoke(walls, ["config", "set", "claude.instructions", "false", "--global"])
    assert out.exit_code == 1 and "Upgrade walls" in out.output and path.read_text().startswith("format = 2")
    for bad in ("0", "true", '"2"', "1.0"):
        path.write_text(f"format = {bad}\n")
        with pytest.raises(C.ConfigError, match="whole number from 1"):
            C.load_raw()
    for text in ("[shell]\nnew_one = 1\n", "[bogus]\nx = 1\n"):       # a new setting, without a new number
        path.write_text(text)
        with pytest.raises(C.ConfigError, match="unknown .* a newer walls wrote it"):
            C.load_raw()


def test_the_format_number_is_no_setting(env, monkeypatch):
    path = C.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("format = 1\n[claude]\ninstructions = false\n")
    raw = C.load_raw()
    assert raw == {"claude": {"instructions": False}}
    C.save_raw(raw)
    assert "format" not in path.read_text()             # versions before 0.6.0 can read the file
    monkeypatch.setattr(C, "FORMAT", 2)
    C.save_raw(raw)
    assert path.read_text().startswith("format = 2\n") and C.load_raw() == raw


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
    # an entry inside the walled folder is kept, and needs no mount of its own
    assert entries == [r(env_bin), r(conda / "bin"), r(homebin), r(cwdbin), r(other)]


def test_host_path_never_widens_to_top_level(tmp_path):
    mounts, _ = host_path_mounts("/opt/bin:/usr/local/bin", ["/usr/*"], str(tmp_path))
    assert mounts == (["/opt/bin"] if os.path.isdir("/opt/bin") else [])
    # /bin is a symlink to /usr/bin on merged-/usr systems; mounts are real paths
    assert host_path_mounts("/bin", [], str(tmp_path))[0] == [os.path.realpath("/bin")]


def test_box_prompt_mirrors_the_host_prompt(env):
    from walls.shellenv import FALLBACK_PROMPT, box_prompt

    magenta = r"\[\e[1;35m\][walls]\[\e[0m\] "
    L = _build(_at_work(), env["proj"], env["home"])
    assert "PS1=" + shlex.quote(magenta + r"\u@\h \w: ") in L.rcfile_text

    assert box_prompt("host", "[w] ", None) == "[w] " + FALLBACK_PROMPT
    # a host prompt that runs commands would fail in a box at every prompt
    assert box_prompt("host", "[w] ", r"$(__git_ps1) \w ") == "[w] " + FALLBACK_PROMPT
    assert box_prompt("host", "[w] ", "`date` > ") == "[w] " + FALLBACK_PROMPT
    # a prompt of one's own is used as it is, and the prefix can be dropped
    assert box_prompt("$(x) > ", "", r"\w: ") == "$(x) > "
    L = _build(_at_work({"shell": {"prompt": "> ", "prompt_prefix": "[$BOX] "}}), env["proj"], env["home"])
    assert "PS1='[$BOX] > '" in L.rcfile_text


def test_capture_host_shell_reads_aliases_and_prompt(env, monkeypatch):
    from walls.shellenv import capture_host_shell

    (env["home"] / ".bashrc").write_text("alias ll='ls -l'\nPS1='\\w: '\n")
    assert capture_host_shell() == (["alias ll='ls -l'"], r"\w: ")
    monkeypatch.setenv("PATH", str(env["tmp"] / "nowhere"))  # no bash to ask
    assert capture_host_shell() == ([], None)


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
    cfg = _at_work()
    L = _build(cfg, env["proj"], env["home"])
    a = L.argv
    assert a[:2] == ["apptainer", "exec"]
    for flag in ("--userns", "--contain", "--cleanenv", "--writable-tmpfs"):
        assert flag in a
    assert a[a.index("--no-mount") + 1] == "bind-paths,hostfs"
    assert a[a.index("--home") + 1] == f"{env['home'] / '.walls/home'}:/home/u"
    binds = _binds(a)
    assert f"{env['proj']}:/work" in binds
    assert f"{L.rcfile}:{RCFILE_IN_BOX}:ro" in binds
    assert a[-4:] == ["bash", "--rcfile", RCFILE_IN_BOX, "-i"]
    assert L.workdir.parent == env["home"] / ".walls/work"
    assert L.box == "proj"


def test_build_command_runs_command(env):
    L = _build(_at_work(), env["proj"], env["home"], command=["claude", "--resume"])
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
    cfg = _at_work({"mounts": {"ro": [str(sub)]}})
    L = _build(cfg, env["proj"], env["home"], extra_ro=[str(ref)], extra_rw=[str(sub)])
    binds = _binds(L.argv)
    # parent before child; rw wins for the same path
    assert binds.index(f"{ref}:{ref}:ro") < binds.index(f"{sub}:{sub}:rw")
    assert f"{sub}:{sub}:ro" not in binds


def test_env_pass_only_set_vars(env):
    cfg = _at_work()
    L = _build(cfg, env["proj"], env["home"],
               environ={"HOME": str(env["home"]), "TERM": "xterm", "SECRET": "s"})
    envs = [L.argv[i + 1] for i, x in enumerate(L.argv) if x == "--env"]
    assert "TERM=xterm" in envs
    assert not any(e.startswith(("SECRET", "LANG=")) for e in envs)


def test_the_slurm_account_of_the_shell_is_handed_to_a_box_and_no_other_slurm_variable(env):
    L = _build(_at_work(), env["proj"], env["home"],
               environ={"HOME": str(env["home"]), "SLURM_ACCOUNT": "proj", "SBATCH_ACCOUNT": "other",
                        "SLURM_JOB_ID": "7", "SLURM_CONF": "/etc/slurm/slurm.conf"})
    envs = [L.argv[i + 1] for i, x in enumerate(L.argv) if x == "--env"]
    assert "SLURM_ACCOUNT=proj" in envs
    assert not any(e.startswith(("SBATCH_", "SLURM_JOB_ID", "SLURM_CONF")) for e in envs)


@pytest.mark.parametrize("which", ["home", "root", "home_parent"])
def test_refuses_dangerous_cwd(env, which):
    cwd = {"home": env["home"], "root": Path("/"), "home_parent": env["home"].parent}[which]
    with pytest.raises(LaunchError, match="refusing"):
        _build(C.effective({}), cwd, env["home"])


def test_refuses_cwd_containing_walls_dirs(env):
    cfg = C.effective({"paths": {"home": str(env["proj"] / "ch")}})
    with pytest.raises(LaunchError, match="relies on"):
        _build(cfg, env["proj"], env["home"])


def test_refuses_rw_home(env):
    with pytest.raises(LaunchError, match="home folder"):
        _build(C.effective({}), env["proj"], env["home"], extra_rw=[str(env["home"])])


def test_host_path_in_command(env):
    t = env["tmp"]
    conda_bin = t / "conda" / "bin"
    conda_bin.mkdir(parents=True)
    assert C.DEFAULTS["path"]["mount_host_path"] is True
    environ = {"HOME": str(env["home"]), "PATH": f"{conda_bin}:/usr/bin:/bin"}
    # the folder the entry lies in is mounted only when it is named (path.parents)
    L = _build(_at_work(), env["proj"], env["home"], environ=environ)
    assert f"{conda_bin}:{conda_bin}:ro" in _binds(L.argv)
    assert L.path_mounts == [str(conda_bin)] and L.path_alone == [(str(conda_bin), str(t / "conda"))]
    assert str(conda_bin) in L.rcfile_text
    assert L.warnings == []
    for named in (t / "conda", t):                      # itself, or a folder it lies in
        L = _build(_at_work({"path": {"parents": [str(named)]}}), env["proj"], env["home"], environ=environ)
        assert f"{t / 'conda'}:{t / 'conda'}:ro" in _binds(L.argv)
        assert L.path_mounts == [str(t / "conda")] and L.path_alone == []
    # naming the bin folder itself names nothing
    L = _build(_at_work({"path": {"parents": [str(conda_bin)]}}), env["proj"], env["home"], environ=environ)
    assert L.path_mounts == [str(conda_bin)]
    # a parent that is mounted anyway is not reported as missing
    L = _build(_at_work({"mounts": {"ro": [str(t / "conda")]}}), env["proj"], env["home"], environ=environ)
    assert L.path_alone == []

    off = _build(_at_work({"path": {"mount_host_path": False}}), env["proj"], env["home"], environ=environ)
    assert off.path_mounts == [] and str(conda_bin) not in off.rcfile_text
    assert not any(str(t / "conda") in b for b in _binds(off.argv))


def test_host_path_entries_inside_the_walled_folder(env):
    cwd = Path("/scratch/u/kmt/proj")
    env_bin = cwd / ".pixi/envs/default/bin"
    environ = {"HOME": str(env["home"]), "PATH": f"{env_bin}:/usr/bin:{cwd}"}
    real_isdir = os.path.isdir
    with pytest.MonkeyPatch.context() as mp:
        # the folder need not exist on the machine that runs the tests
        mp.setattr(os.path, "isdir", lambda p: str(p).startswith(str(cwd)) or real_isdir(p))
        host = _build(C.effective({}), cwd, env["home"], environ=environ)
        fixed = _build(_at_work(), cwd, env["home"], environ=environ)
    # mounted at its own path: the entries are valid in the box as they are
    assert f'export PATH="$PATH":{env_bin}:{cwd}\n' in host.rcfile_text
    # mounted at /work: the entries follow the folder
    assert 'export PATH="$PATH":/work/.pixi/envs/default/bin:/work\n' in fixed.rcfile_text
    for L in (host, fixed):
        assert L.path_entries == [str(env_bin), str(cwd)]   # host paths
        assert L.path_mounts == [] and L.warnings == []
        assert not any(str(env_bin) in b for b in _binds(L.argv))


def test_host_path_reports_every_skipped_entry(env, monkeypatch):
    # both entries would hide something in the box home, so both are skipped
    box_home = env["home"] / ".walls/home"
    for name in (".local", ".tools"):
        (box_home / name / "bin").mkdir(parents=True)
        (box_home / name / "bin" / "tool").write_text("")
    environ = {"HOME": str(env["home"]),
               "PATH": "/home/u/.local/bin:/home/u/.tools/bin:/usr/bin"}
    real_isdir = os.path.isdir
    # the entries need not exist on the machine that runs the tests
    monkeypatch.setattr(os.path, "isdir", lambda p: str(p).startswith("/home/u/") or real_isdir(p))
    L = _build(_at_work(), env["proj"], env["home"], environ=environ)
    monkeypatch.undo()
    assert L.path_mounts == []
    assert len(L.warnings) == 2
    assert any("skipped /home/u/.local" in w for w in L.warnings)
    assert any("skipped /home/u/.tools" in w for w in L.warnings)


def test_private_pid_is_the_default(env):
    on = _build(_at_work(), env["proj"], env["home"])
    assert on.private_pid and "--pid" in on.argv and "--ipc" in on.argv
    assert on.argv.index("--pid") < on.argv.index(str(on.image))
    off = _build(_at_work({"apptainer": {"private_pid": False}}), env["proj"], env["home"])
    assert not off.private_pid and "--pid" not in off.argv and "--ipc" not in off.argv


def test_no_box_without_private_pid_support(env, monkeypatch):
    """A host that cannot give a private process namespace gets no box, not a weaker one."""
    import walls.launch as L

    cfg = _at_work({"paths": {"images": str(env["tmp"] / "img"), "work": str(env["tmp"] / "w")}})
    (env["tmp"] / "img").mkdir()
    launch = _build(cfg, env["proj"], env["home"])
    launch.image.write_text("sif")
    before = list(launch.argv)

    monkeypatch.setattr(L, "private_pid_supported", lambda: False)
    with pytest.raises(LaunchError, match="process namespace"):
        L.prepare(launch)
    assert launch.argv == before and not launch.rcfile.exists()

    monkeypatch.setattr(L, "private_pid_supported", lambda: True)
    L.prepare(launch)
    assert launch.rcfile.exists()

    # switched off explicitly: the host is not even asked
    monkeypatch.setattr(L, "private_pid_supported", lambda: 1 / 0)
    shared = _build(C.merge(cfg, {"apptainer": {"private_pid": False}}), env["proj"], env["home"])
    L.prepare(shared)


def test_shadows_home(tmp_path):
    """Binds must not cover the box home or hide what is in the box home folder."""
    ch = tmp_path / "ch"
    (ch / ".local" / "bin").mkdir(parents=True)
    assert "would hide" in _shadows_home(Path("/home/u/.local"), "/home/u", ch)
    assert "would cover" in _shadows_home(Path("/home"), "/home/u", ch)
    assert _shadows_home(Path("/home/u/miniforge3"), "/home/u", ch) is None
    # the runtime leaves an empty mount point behind; that must not block the next launch
    (ch / "miniforge3").mkdir()
    assert _shadows_home(Path("/home/u/miniforge3"), "/home/u", ch) is None
    (ch / "notes").write_text("x")
    assert "would hide" in _shadows_home(Path("/home/u/notes"), "/home/u", ch)
    assert _shadows_home(Path("/opt/x"), "/home/u", ch) is None


def test_aliases_in_rcfile_only_when_enabled(env):
    al = ["alias ll='ls -l'"]
    off = _build(_at_work(), env["proj"], env["home"], aliases=al)
    assert "alias ll" not in off.rcfile_text
    on = _build(_at_work({"shell": {"import_aliases": True}}), env["proj"], env["home"], aliases=al)
    assert "alias ll='ls -l'" in on.rcfile_text


def test_workdir_default_is_the_host_path(env):
    assert C.DEFAULTS["mounts"]["workdir"] == "host"
    cwd = Path("/scratch/u/kmt/proj")
    L = _build(C.effective({}), cwd, env["home"])
    binds = _binds(L.argv)
    assert f"{cwd}:{cwd}:rw" in binds
    assert L.argv[L.argv.index("--pwd") + 1] == str(cwd)
    assert not any(b.endswith(":/work") for b in binds)


def test_workdir_at_a_fixed_path(env):
    L = _build(_at_work(), env["proj"], env["home"])
    binds = _binds(L.argv)
    assert f"{env['proj']}:/work" in binds
    assert L.argv[L.argv.index("--pwd") + 1] == "/work"
    assert f"{env['proj']}:{env['proj']}:rw" not in binds


@pytest.mark.parametrize("cwd", ["/opt", "/srv", "/tmp/proj", "/opt/foo/proj", "/home/other/proj",
                                 "/home/u/.local/proj"])
def test_workdir_default_fails_instead_of_falling_back(env, cwd):
    # ~/.local in the box home holds the Claude Code install
    (env["home"] / ".walls/home/.local/bin").mkdir(parents=True)
    with pytest.raises(LaunchError) as exc:
        _build(C.effective({}), Path(cwd), env["home"])
    msg = str(exc.value)
    assert "at its own path" in msg
    assert "walls run --workdir /work" in msg
    assert "walls config set mounts.workdir /work'" in msg


def test_cli_default_workdir_fails_with_a_message(env, monkeypatch):
    if env["proj"].parts[1] != "tmp":
        pytest.skip("the temporary folder is not under /tmp")
    monkeypatch.chdir(env["proj"])
    r = CliRunner().invoke(walls, ["run", "--dry-run"])
    assert r.exit_code != 0
    assert "apptainer exec" not in r.output
    assert "walls run --workdir /work" in r.output
    r = CliRunner().invoke(walls, ["run", "--workdir", "/work", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert f"{env['proj']}:/work" in r.output


def test_workdir_host_direct_under_box_home(env):
    # a project one level under the box home needs no scaffold: the parent
    # (the box home) already exists in the box.
    cwd = Path("/home/u/proj")
    L = _build(C.effective({"mounts": {"workdir": "host"}}), cwd, env["home"])
    binds = _binds(L.argv)
    assert f"{cwd}:{cwd}:rw" in binds
    assert L.argv[L.argv.index("--pwd") + 1] == str(cwd)
    assert L.scaffold is None
    assert not any(b.endswith(":/work") for b in binds)


def test_workdir_host_scaffolds_deep_path(env):
    # a deep project outside the home gets a single read-only scaffold bind at
    # its top ancestor, the folder read-write on top, parent bound first.
    cwd = Path("/scratch/u/kmt/proj")
    L = _build(C.effective({"mounts": {"workdir": "host"}}), cwd, env["home"])
    binds = _binds(L.argv)
    scaffold = f"{L.workdir}/scaffold/scratch:/scratch:ro"
    rw = f"{cwd}:{cwd}:rw"
    assert scaffold in binds
    assert rw in binds
    assert binds.index(scaffold) < binds.index(rw)
    assert L.argv[L.argv.index("--pwd") + 1] == str(cwd)
    # the whole empty tree, down to the project's own mount point, is created
    assert L.scaffold == f"{L.workdir}/scaffold/scratch/u/kmt/proj"


def test_workdir_host_scaffolds_under_box_home(env):
    # a project several levels under the box home scaffolds at the first level
    # below the home (whose parent, the home, already exists).
    cwd = Path("/home/u/a/b/proj")
    L = _build(C.effective({"mounts": {"workdir": "host"}}), cwd, env["home"])
    binds = _binds(L.argv)
    assert f"{L.workdir}/scaffold/a:/home/u/a:ro" in binds
    assert f"{cwd}:{cwd}:rw" in binds
    assert L.scaffold == f"{L.workdir}/scaffold/a/b/proj"


def test_workdir_host_refuses_system_dir(env):
    with pytest.raises(LaunchError):
        _build(C.effective({"mounts": {"workdir": "host"}}),
               Path("/opt/foo/proj"), env["home"])


def test_workdir_validation(env):
    import pytest as _pt
    with _pt.raises(C.ConfigError):
        C.validate_table({"mounts": {"workdir": "relative/path"}}, "t")
    C.validate_table({"mounts": {"workdir": "host"}}, "t")
    C.validate_table({"mounts": {"workdir": "/srv"}}, "t")


def test_color_aliases_keeps_only_plain_colour_options():
    keep = [
        "alias ls='ls --color=always'",
        "alias ll='ls -oh --color=auto'",
        "alias grep='grep --colour'",
    ]
    drop = [
        "alias rm='rm -i'",
        "alias la='ls -A -color=always'",
        "alias x='/opt/bin/ls --color=auto'",
        "alias y='ls --color=auto; rm -rf ~'",
        "alias z='ls --color=auto $(date)'",
        "alias w='ls --color=auto /host/path'",
    ]
    assert color_aliases(keep + drop) == keep


def test_colour_aliases_and_variables_by_default(env):
    al = ["alias ls='ls --color=auto'", "alias rm='rm -i'"]
    environ = {"HOME": str(env["home"]), "LS_COLORS": "di=01;34", "NO_COLOR": "1"}
    L = _build(_at_work(), env["proj"], env["home"], aliases=al, environ=environ)
    assert "alias ls='ls --color=auto'" in L.rcfile_text
    assert "alias rm" not in L.rcfile_text
    envs = [L.argv[i + 1] for i, x in enumerate(L.argv) if x == "--env"]
    assert "LS_COLORS=di=01;34" in envs and "NO_COLOR=1" in envs
    off = _build(_at_work({"shell": {"import_color_aliases": False}}),
                 env["proj"], env["home"], aliases=al)
    assert "alias" not in off.rcfile_text


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def test_cli_config_and_dry_run(env, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(env["proj"])
    r = runner.invoke(walls, ["config", "set", "shell.import_aliases", "true"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(walls, ["config", "show"])
    assert "import_aliases = true" in r.output
    r = runner.invoke(walls, ["config", "get", "shell.import_aliases"])
    assert r.output.strip() == "true"
    monkeypatch.chdir(env["tmp"] / "shared")
    r = runner.invoke(walls, ["config", "get", "shell.import_aliases"])
    assert r.output.strip() == "false"
    monkeypatch.chdir(env["proj"])
    r = runner.invoke(walls, ["run", "--no-aliases", "--workdir", "/work", "--dry-run", "--", "claude", "-c"])
    assert r.exit_code == 0, r.output
    assert "apptainer exec" in r.output
    assert r.output.rstrip().endswith("walls claude -c")


def test_cli_config_scope(env, monkeypatch):
    """Changes go to the current folder unless --global or --folder DIR is given."""
    runner = CliRunner()
    proj, other = str(env["proj"]), str(env["tmp"] / "shared")
    monkeypatch.chdir(proj)
    assert runner.invoke(walls, ["config", "add", "mounts.ro", other]).exit_code == 0
    raw = C.load_raw()
    assert raw["folders"][C.folder_key(proj)]["mounts"]["ro"] == [other]
    assert "mounts" not in raw

    assert runner.invoke(walls, ["config", "set", "shell.prompt_prefix", "g", "--global"]).exit_code == 0
    assert runner.invoke(walls, ["config", "set", "shell.prompt_prefix", "o", "--folder", other]).exit_code == 0
    raw = C.load_raw()
    assert raw["shell"]["prompt_prefix"] == "g"
    assert raw["folders"][C.folder_key(other)]["shell"]["prompt_prefix"] == "o"
    assert "shell" not in raw["folders"][C.folder_key(proj)]

    r = runner.invoke(walls, ["config", "show"])
    assert "ro = " in r.output and "prompt_prefix" not in r.output
    r = runner.invoke(walls, ["config", "show", "--global"])
    assert 'prompt_prefix = "g"' in r.output and "folders" in r.output

    assert runner.invoke(walls, ["config", "remove", "mounts.ro", other]).exit_code == 0
    assert C.load_raw()["folders"][C.folder_key(proj)]["mounts"]["ro"] == []
    assert runner.invoke(walls, ["config", "unset", "shell.prompt_prefix", "--global"]).exit_code == 0
    assert "shell" not in C.load_raw()

    r = runner.invoke(walls, ["config", "set", "shell.prompt", "host", "--global", "--folder", other])
    assert r.exit_code != 0 and "not both" in r.output
    r = runner.invoke(walls, ["config", "set", "paths.home", "/x"])
    assert r.exit_code != 0 and "--global" in r.output


def test_cli_run_mounts_a_folder_read_only(env, monkeypatch):
    runner = CliRunner()
    monkeypatch.chdir(env["proj"])
    ref = env["tmp"] / "ref"
    ref.mkdir()
    r = runner.invoke(walls, ["run", "--ro", str(ref), "--workdir", "/work", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert f"{ref}:{ref}:ro" in r.output


def test_cli_refuses_home(env, monkeypatch):
    monkeypatch.chdir(env["home"])
    r = CliRunner().invoke(walls, ["run", "--dry-run"])
    assert r.exit_code != 0
    assert "home folder" in r.output


def test_cli_only_run_starts_a_box(env, monkeypatch):
    monkeypatch.chdir(env["proj"])
    monkeypatch.setattr("walls.cli.build_command", lambda *a, **kw: pytest.fail("a box would start"))
    bare = CliRunner().invoke(walls, [])
    assert bare.exit_code == 0 and bare.output == CliRunner().invoke(walls, ["--help"]).output
    for args in (["--ro", "/"], ["--dry-run"], ["/"], ["run", "/"]):
        assert CliRunner().invoke(walls, args).exit_code == 2, args
    r = CliRunner().invoke(walls, ["--", "claude"])                 # not the command 'walls claude'
    assert r.exit_code == 2 and "walls run -- COMMAND" in r.output


def test_cli_the_lists_of_commands_are_not_cut_short():
    """On 80 columns click ends a first line that does not fit with '...'."""
    def groups(command, path):
        if hasattr(command, "commands"):
            yield path
            for name, sub in command.commands.items():
                yield from groups(sub, [*path, name])

    for path in groups(walls, []):
        out = CliRunner().invoke(walls, [*path, "--help"], terminal_width=80).output
        listed = out.split("Commands:\n")[1]
        assert "..." not in listed, listed


def test_cli_mistyped_subcommand(env, monkeypatch):
    monkeypatch.chdir(env["proj"])
    r = CliRunner().invoke(walls, ["confg"])
    assert r.exit_code != 0
    assert "No such command" in r.output


def test_cli_help_lists_subcommands():
    r = CliRunner().invoke(walls, ["--help"])
    for sub in ("run", "setup", "image", "config", "claude", "doctor"):
        assert sub in r.output


def test_setup_never_writes_through_a_box_symlink(tmp_path):
    """The box home folder is box-writable: a link planted there must not be followed."""
    from walls.provision import BASHRC_STUB, ensure_dirs

    ch = tmp_path / "ch"
    cfg = C.effective({"paths": {"home": str(ch), "work": str(tmp_path / "w"),
                                 "images": str(tmp_path / "i")}})
    ensure_dirs(cfg)
    assert (ch / ".bashrc").read_text() == BASHRC_STUB

    (ch / ".bashrc").write_text("mine\n")  # an existing file is kept
    ensure_dirs(cfg)
    assert (ch / ".bashrc").read_text() == "mine\n"

    outside = tmp_path / "outside-the-box"
    (ch / ".bashrc").unlink()
    (ch / ".bashrc").symlink_to(outside)  # dangling link, as a program in a box could leave
    ensure_dirs(cfg)
    assert not outside.exists()
    assert (ch / ".bashrc").is_symlink()


def test_claude_installed_resolves_box_home_link(tmp_path):
    from walls.provision import claude_binary, claude_installed

    cfg = C.effective({"paths": {"home": str(tmp_path / "ch")}})
    assert not claude_installed(cfg, user="someone")
    link = claude_binary(cfg)
    link.parent.mkdir(parents=True)
    # the installer links to a path that only exists inside the box
    link.symlink_to("/home/someone/.local/share/claude/versions/1.2.3")
    assert not link.exists()
    assert not claude_installed(cfg, user="someone")  # target missing in claude home
    target = tmp_path / "ch" / ".local" / "share" / "claude" / "versions" / "1.2.3"
    target.parent.mkdir(parents=True)
    target.write_text("")
    assert claude_installed(cfg, user="someone")
    assert not claude_installed(cfg, user="other")  # link points outside the box home


# --------------------------------------------------------------------------
# glibc compatibility of host programs
# --------------------------------------------------------------------------

def _glibc_program():
    """A glibc-linked program on this machine, or skip the test."""
    import sys

    from walls import glibc as G

    for cand in (os.path.realpath(sys.executable), "/bin/sh", "/bin/ls"):
        if G.required_glibc(cand):
            return os.path.realpath(cand)
    pytest.skip("no glibc-linked program found")


def test_glibc_versions():
    from walls import glibc as G

    assert G.parse_version("glibc 2.34") == (2, 34)
    assert G.parse_version("musl") is None
    assert G.format_version((2, 9)) == "2.9"
    assert (2, 9) < (2, 34)  # compared as numbers, not as text


def test_required_glibc(tmp_path):
    from walls import glibc as G

    script = tmp_path / "script"
    script.write_text("#!/bin/sh\necho GLIBC_9.99\n")
    assert G.required_glibc(script) is None
    assert G.required_glibc(tmp_path / "missing") is None
    truncated = tmp_path / "truncated"
    truncated.write_bytes(b"\x7fELF\x02\x01\x01" + b"\0" * 20)
    assert G.required_glibc(truncated) is None
    need = G.required_glibc(_glibc_program())
    assert need is not None and (2, 0) <= need < (3, 0)


def test_programs_needing_newer(tmp_path):
    from walls import glibc as G

    prog = _glibc_program()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "tool").symlink_to(prog)
    (bindir / "again").symlink_to(prog)  # same file: looked at once
    (bindir / "script").write_text("#!/bin/sh\n")
    (bindir / "script").chmod(0o755)
    dirs = [str(bindir), str(tmp_path / "missing")]
    assert G.programs_needing_newer(dirs, (99, 0)) == (1, [])
    checked, too_new = G.programs_needing_newer(dirs, (2, 0))
    assert checked == 1
    assert too_new == [(str(bindir / "again"), G.required_glibc(prog))]
    assert "1 program(s)" in G.describe(too_new, (2, 0))


def test_launch_warning():
    from walls import glibc as G

    assert G.launch_warning((2, 34), (2, 39)) is None
    assert G.launch_warning((2, 34), (2, 34)) is None
    assert G.launch_warning(None, (2, 34)) is None
    assert G.launch_warning((2, 34), None) is None
    msg = G.launch_warning((2, 39), (2, 34))
    assert "2.39" in msg and "2.34" in msg


def test_image_glibc_is_cached(tmp_path, monkeypatch):
    from walls import glibc as G

    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "walls-home"))
    image = tmp_path / "img.sif"
    image.write_text("x")
    count = tmp_path / "count"
    fake = tmp_path / "apptainer"
    fake.write_text(f"#!/bin/sh\necho run >> {count}\necho 'glibc 2.31'\n")
    fake.chmod(0o755)

    assert G.image_glibc(image) is None  # not cached and nothing to ask with
    assert G.image_glibc(tmp_path / "missing.sif", str(fake)) is None
    assert G.image_glibc(image, str(fake)) == (2, 31)
    assert G.image_glibc(image, str(fake)) == (2, 31)
    assert G.image_glibc(image) == (2, 31)
    assert count.read_text().count("run") == 1

    image.write_text("changed image")  # a new image file is asked again
    assert G.image_glibc(image, str(fake)) == (2, 31)
    assert count.read_text().count("run") == 2

    # an image without glibc is remembered as such
    fake.write_text("#!/bin/sh\nexit 1\n")
    other = tmp_path / "musl.sif"
    other.write_text("y")
    assert G.image_glibc(other, str(fake)) is None
    assert str(other) in G.cache_file().read_text()


@pytest.fixture
def fake_pull(env):
    """A config whose container runtime is a script that creates the pulled file."""
    fake = env["tmp"] / "apptainer"
    fake.write_text('#!/bin/sh\nfor a; do last2=$prev; prev=$a; done\necho "$prev" > "$last2"\n')
    fake.chmod(0o755)
    C.save_raw({"apptainer": {"binary": str(fake)}})
    return env["home"] / ".walls/images"


def test_image_pull_without_arguments_pulls_ubuntu(env, fake_pull):
    assert C.DEFAULTS["image"]["default"] == C.DEFAULTS["image"]["source_name"] == "ubuntu"
    r = CliRunner().invoke(walls, ["image", "pull"])
    assert r.exit_code == 0, r.output
    assert (fake_pull / "ubuntu.sif").read_text().strip() == C.DEFAULTS["image"]["source"]

    # the name does not follow a different default image
    raw = C.load_raw()
    C.set_value(raw, "image.default", "other")
    C.save_raw(raw)
    (fake_pull / "ubuntu.sif").unlink()
    assert CliRunner().invoke(walls, ["image", "pull"]).exit_code == 0
    assert (fake_pull / "ubuntu.sif").exists()
    # ...but an explicit source without --name still goes to the default image
    assert CliRunner().invoke(walls, ["image", "pull", "docker://x"]).exit_code == 0
    assert (fake_pull / "other.sif").read_text().strip() == "docker://x"


def test_setup_asks_to_pull_when_there_is_no_image(env, fake_pull):
    r = CliRunner().invoke(walls, ["setup", "--no-claude"], input="n\n")
    assert r.exit_code == 0, r.output
    assert "No image has been pulled yet" in r.output
    assert not (fake_pull / "ubuntu.sif").exists()

    r = CliRunner().invoke(walls, ["setup", "--no-claude"], input="y\n")
    assert r.exit_code == 0, r.output
    assert (fake_pull / "ubuntu.sif").exists()

    r = CliRunner().invoke(walls, ["setup", "--no-claude"])  # nothing left to ask
    assert r.exit_code == 0, r.output
    assert "Pull" not in r.output


def test_setup_pull_becomes_default_when_the_configured_one_is_missing(env, fake_pull):
    raw = C.load_raw()
    C.set_value(raw, "image.default", "gone")
    C.save_raw(raw)
    r = CliRunner().invoke(walls, ["setup", "--no-claude", "--yes"])
    assert r.exit_code == 0, r.output
    assert (fake_pull / "ubuntu.sif").exists()
    assert C.load_raw()["image"]["default"] == "ubuntu"


def test_setup_with_another_image_but_no_default(env, fake_pull):
    fake_pull.mkdir(parents=True)
    (fake_pull / "mine.sif").write_text("sif")
    # declined: no pull, and Claude Code is not attempted without an image
    r = CliRunner().invoke(walls, ["setup", "--shared-home"], input="n\n")
    assert r.exit_code == 0, r.output
    assert "images you have: mine" in r.output
    assert not (fake_pull / "ubuntu.sif").exists()
    assert "walls image use" in r.output
    assert "Claude Code was not installed" in r.output and "Install Claude Code" not in r.output

    r = CliRunner().invoke(walls, ["setup", "--no-claude"], input="y\n")
    assert r.exit_code == 0, r.output
    assert (fake_pull / "ubuntu.sif").exists()


def test_setup_does_not_pull_when_the_default_points_elsewhere(env, fake_pull):
    fake_pull.mkdir(parents=True)
    (fake_pull / "ubuntu.sif").write_text("sif")
    raw = C.load_raw()
    C.set_value(raw, "image.default", "gone")
    C.save_raw(raw)
    r = CliRunner().invoke(walls, ["setup", "--no-claude", "--yes"])
    assert r.exit_code == 0, r.output
    assert "Pull" not in r.output and "walls image use" in r.output


def test_walls_home_variable_moves_everything(env, monkeypatch):
    assert C.config_path() == env["home"] / ".walls/config.toml"
    monkeypatch.setenv("WALLS_HOME", str(env["tmp"] / "elsewhere"))
    assert C.config_path() == env["tmp"] / "elsewhere/config.toml"
    cfg = C.effective({"paths": {"work": "/scratch/w"}})
    assert cfg["paths"]["home"] == str(env["tmp"] / "elsewhere/home")
    assert cfg["paths"]["images"] == str(env["tmp"] / "elsewhere/images")
    assert cfg["paths"]["work"] == "/scratch/w"  # a chosen location is kept


def test_the_walls_folder_cannot_be_walled(env):
    C.save_raw({})
    with pytest.raises(LaunchError):
        _build(C.effective({}), env["home"] / ".walls", env["home"])


@pytest.fixture
def legacy(env):
    """The files of a walls version from before ~/.walls, in their old places."""
    home = env["home"]
    (home / "claude-home/.local/bin").mkdir(parents=True)
    (home / "claude-home/.local/bin/claude").symlink_to("/home/u/.local/share/claude/versions/1")
    (home / "claude-work/proj-1234").mkdir(parents=True)
    (home / ".local/share/walls/images").mkdir(parents=True)
    (home / ".local/share/walls/images/mine.sif").write_text("sif")
    (home / ".config/walls").mkdir(parents=True)
    (home / ".config/walls/config.toml").write_text(
        '[image]\ndefault = "mine"\n[paths]\nwork_root = "~/claude-work"\n')
    (home / ".cache/walls").mkdir(parents=True)
    (home / ".cache/walls/image-glibc.json").write_text("{}")
    return home


def test_old_files_do_not_stop_other_commands(env, legacy, monkeypatch):
    monkeypatch.chdir(env["proj"])
    assert CliRunner().invoke(walls, ["image", "list"]).exit_code == 0
    assert CliRunner().invoke(walls, ["config", "show"]).exit_code == 0
    r = CliRunner().invoke(walls, ["doctor"])
    assert "'walls setup' offers to move it" in r.output


def test_setup_goes_on_when_the_move_is_declined(env, legacy):
    r = CliRunner().invoke(walls, ["setup", "--no-claude", "--no-image"], input="n\n")
    assert r.exit_code == 0, r.output
    assert "nothing was moved" in r.output
    assert (legacy / "claude-home/.local/bin/claude").is_symlink()
    assert (legacy / ".walls/home/.bashrc").exists()
    assert C.load_raw()["image"]["default"] == "ubuntu"  # a fresh config, not the old one


def test_setup_moves_old_files_into_the_walls_folder(env, legacy):
    r = CliRunner().invoke(walls, ["setup", "--no-claude", "--no-image"], input="y\n")
    assert r.exit_code == 0, r.output
    w = legacy / ".walls"
    assert (w / "home/.local/bin/claude").is_symlink()
    assert (w / "images/mine.sif").read_text() == "sif"
    raw = C.load_raw()
    assert raw["image"]["default"] == "mine"
    # a location named in the old file is kept, under the new key
    assert raw["paths"] == {"work": "~/claude-work"}
    assert (legacy / "claude-work/proj-1234").is_dir() and not (w / "work").exists()
    for gone in ("claude-home", ".config/walls", ".local/share/walls", ".cache/walls"):
        assert not (legacy / gone).exists(), gone
    assert CliRunner().invoke(walls, ["image", "list"]).exit_code == 0


def test_old_files_are_left_alone_when_the_new_place_is_in_use(env, legacy):
    from walls import provision as P

    (legacy / ".walls/home").mkdir(parents=True)
    (legacy / ".walls/home/keep").write_text("x")
    C.save_raw({})
    found = {i.what: i.movable for i in P.find_legacy()}
    assert found == {"configuration": False, "home folder": False,
                     "work folder": True, "images folder": True}
    P.migrate(P.find_legacy())
    assert (legacy / "claude-home/.local/bin/claude").is_symlink()
    assert (legacy / ".walls/work/proj-1234").is_dir()
    assert (legacy / ".config/walls/config.toml").exists()


def test_run_in_box_builds_a_plain_box(env, monkeypatch):
    """The admin box ignores the user's mounts, PATH and alias settings."""
    from walls import provision as P

    cfg = C.effective({"mounts": {"ro": ["/opt"], "workdir": "host"},
                       "path": {"mount_host_path": True}, "shell": {"import_aliases": True}})
    seen = {}
    monkeypatch.setattr(P, "find_apptainer", lambda cfg, *a, **k: "apptainer", raising=False)
    monkeypatch.setattr("walls.launch.find_apptainer", lambda cfg, *a, **k: "apptainer")
    monkeypatch.setattr(P, "prepare", lambda launch: None)
    monkeypatch.setattr(P, "supervise", lambda argv, **kw: seen.setdefault("argv", argv) and 0)
    assert P.run_in_box(cfg, "true") == 0
    binds = _binds(seen["argv"])
    admin = env["home"] / ".walls/work/_walls-admin"
    assert f"{admin}:/work" in binds
    assert not any(b.startswith("/opt") for b in binds)
    assert seen["argv"][-3:] == ["bash", "-c", "true"]


def test_setup_and_claude_commands_can_run_without_private_pid(env, fake_pull, monkeypatch):
    """On a host that refuses a private process namespace the advice names the command."""
    from walls import launch as L
    from walls import provision as P

    fake_pull.mkdir(parents=True)
    (fake_pull / "ubuntu.sif").write_text("sif")
    monkeypatch.setattr(L, "private_pid_supported", lambda: False)
    seen = []
    monkeypatch.setattr(P, "supervise", lambda argv, **kw: seen.append(argv) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(seen))    # there once the stand-in ran

    r = CliRunner().invoke(walls, ["setup", "--yes", "--shared-home"])
    assert r.exit_code != 0 and "'walls setup --no-private-pid'" in r.output, r.output
    assert "'srun --pty walls setup'" in r.output
    r = CliRunner().invoke(walls, ["claude", "install"])
    assert r.exit_code != 0 and "'walls claude install --no-private-pid'" in r.output
    assert not seen

    for args in (["setup", "--yes", "--shared-home", "--no-private-pid"], ["claude", "install", "--no-private-pid"],
                 ["claude", "update", "--no-private-pid"]):
        assert CliRunner().invoke(walls, args).exit_code == 0
    assert len(seen) == 3 and all("--pid" not in argv for argv in seen)


def test_fresh_session_keyring_unknown_machine(monkeypatch):
    """On a machine type without a known syscall number nothing is attempted."""
    from walls import launch as L

    monkeypatch.setattr(L.platform, "machine", lambda: "riscv128")
    assert L.fresh_session_keyring() is False


def test_fresh_session_keyring_replaces_keyring():
    """A key in the old session keyring is out of reach after the call."""
    import shutil
    import subprocess

    from walls import launch as L

    keyctl = shutil.which("keyctl")
    if not keyctl or L.platform.machine() not in L._KEYCTL_SYSCALL:
        pytest.skip("needs keyctl and a known machine type")
    code = (
        "import subprocess, sys\n"
        "from walls import launch as L\n"
        "k = subprocess.run([sys.argv[1], 'add', 'user', 'walls_unit_test', 'x', '@s'],"
        " capture_output=True, text=True)\n"
        "if k.returncode: sys.exit(77)\n"
        "ok = L.fresh_session_keyring()\n"
        "r = subprocess.run([sys.argv[1], 'print', k.stdout.strip()], capture_output=True)\n"
        "sys.exit(0 if ok and r.returncode != 0 else 1)\n"
    )
    res = subprocess.run(["keyctl", "session", "-", os.sys.executable, "-c", code, keyctl],
                         capture_output=True, text=True)
    if res.returncode == 77:
        pytest.skip("keyrings are not usable here")
    assert res.returncode == 0, res.stderr


# --------------------------------------------------------------------------
# The container runtime is never taken from a folder a box can write to
# --------------------------------------------------------------------------

def _fake_runtime(folder, name="apptainer"):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / name
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    return str(exe)


def test_find_apptainer_passes_over_one_in_a_box_writable_folder(tmp_path, monkeypatch):
    from walls.launch import find_apptainer

    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "wh"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    cfg = C.effective({}, None)
    proj = tmp_path / "proj"
    planted = _fake_runtime(proj / ".pixi" / "bin")
    in_home = _fake_runtime(Path(str(C.expand(cfg["paths"]["home"]))) / ".local" / "bin")
    good = _fake_runtime(tmp_path / "sys" / "bin")
    monkeypatch.setenv("PATH", os.pathsep.join(
        [os.path.dirname(planted), os.path.dirname(in_home), os.path.dirname(good)]))
    assert find_apptainer(cfg, [proj]) == good
    assert find_apptainer(cfg) == planted            # not a writable place unless named ...
    monkeypatch.chdir(proj)
    assert find_apptainer(cfg) == good               # ... or the current folder
    # a link in a safe folder to a program in a writable one is passed over too
    link = tmp_path / "links"
    link.mkdir()
    os.symlink(planted, link / "apptainer")
    monkeypatch.setenv("PATH", os.pathsep.join([str(link), os.path.dirname(good)]))
    assert find_apptainer(cfg, [proj]) == good
    monkeypatch.chdir(tmp_path / "elsewhere")
    # only writable ones on PATH: refused, not run
    monkeypatch.setenv("PATH", os.path.dirname(planted))
    with pytest.raises(LaunchError, match="a box could have put it there"):
        find_apptainer(cfg, [proj])
    # singularity is still found, and nothing at all is reported as before
    monkeypatch.setenv("PATH", os.path.dirname(_fake_runtime(tmp_path / "s", "singularity")))
    assert find_apptainer(cfg, [proj]).endswith("/s/singularity")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(LaunchError, match="neither"):
        find_apptainer(cfg, [proj])


def test_configured_apptainer_in_a_writable_folder_is_refused(tmp_path, monkeypatch):
    from walls.launch import find_apptainer

    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "wh"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    proj = tmp_path / "proj"
    planted = _fake_runtime(proj / "bin")
    cfg = C.effective({}, None)
    cfg["apptainer"]["binary"] = planted
    with pytest.raises(LaunchError, match="apptainer.binary"):
        find_apptainer(cfg, [proj])
    cfg["apptainer"]["binary"] = _fake_runtime(tmp_path / "opt")
    assert find_apptainer(cfg, [proj]) == str(tmp_path / "opt" / "apptainer")


# --------------------------------------------------------------------------
# walls as the parent of the box: the box ends when walls is told to stop
# --------------------------------------------------------------------------

_BOX = """
import os, signal, subprocess, sys, time
for name in sys.argv[2].split(","):
    if name: signal.signal(getattr(signal, name), signal.SIG_IGN)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(f"{os.getpid()} {child.pid}")
time.sleep(60)
"""


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


@pytest.mark.parametrize("ignored,signame,expected", [
    ("", "SIGTERM", 143),                  # an ordinary program ends on the signal
    ("SIGTERM", "SIGTERM", 129),           # an interactive shell ignores TERM: the hang-up ends it
    ("SIGTERM,SIGHUP", "SIGHUP", 137),     # deaf to both: killed after the grace period
])
def test_supervise_ends_the_box(tmp_path, ignored, signame, expected):
    import signal
    import sys
    import threading
    import time
    from walls.launch import supervise

    pids = tmp_path / "pids"
    signum = getattr(signal, signame)

    def send():
        while not pids.exists() or not pids.read_text().count(" "):
            time.sleep(0.05)
        os.kill(os.getpid(), signum)

    threading.Thread(target=send, daemon=True).start()
    start = time.monotonic()
    rc = supervise([sys.executable, "-c", _BOX, str(pids), ignored], grace=1.0)
    assert rc == expected
    assert time.monotonic() - start < 10
    time.sleep(0.3)
    box, grandchild = map(int, pids.read_text().split())
    assert not _alive(box) and not _alive(grandchild)       # nothing of the box is left
    assert signal.getsignal(signum) in (signal.SIG_DFL, signal.default_int_handler, signal.SIG_IGN) \
        or callable(signal.getsignal(signum))


def test_supervise_returns_the_exit_code_and_passes_interrupts_on(tmp_path):
    import signal
    import sys
    import threading
    import time
    from walls.launch import supervise

    assert supervise([sys.executable, "-c", "import sys; sys.exit(7)"]) == 7
    ready = tmp_path / "ready"

    def interrupt() -> None:                                       # once the box runs, not a set time after the start
        for _ in range(600):
            if ready.exists():
                break
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=interrupt, daemon=True).start()
    # the box is in a session of its own, so walls passes the interrupt on to it; one long sleep would miss
    # an interrupt that comes just before it
    code = "import sys, time; open(sys.argv[1], 'w').close(); [time.sleep(0.05) for _ in range(600)]"
    assert supervise([sys.executable, "-c", code, str(ready)]) == 130


def test_descendants_leaves_out_the_file_system_helpers(tmp_path):
    import subprocess
    import sys
    import time
    from walls.launch import descendants

    import shutil
    helper = tmp_path / "squashfuse_ll"
    shutil.copy(shutil.which("sleep"), helper)
    code = ("import subprocess, sys, time; subprocess.Popen([sys.argv[1], '30']); "
            "subprocess.Popen(['sleep', '30']); time.sleep(30)")
    proc = subprocess.Popen([sys.executable, "-c", code, str(helper)])
    try:
        time.sleep(0.8)
        found = descendants(proc.pid)
        names = sorted(open(f"/proc/{p}/comm").read().strip() for p in found)
        assert names == ["sleep"]
    finally:
        for p in descendants(proc.pid):
            os.kill(p, 9)
        subprocess.run(["pkill", "-9", "-P", str(proc.pid)])
        proc.kill()


def test_names_a_box_chose_are_printed_without_control_characters(env, monkeypatch):
    """Warnings, the dry run and doctor (plan A9)."""
    import click

    from walls import cli as cli_module
    from walls import provision as P

    assert cli_module._shown("a\x1b[2Jb\tc\nd\x07") == "a?[2Jb\tc\nd?"
    runner = CliRunner()
    monkeypatch.chdir(env["proj"])
    odd = env["proj"] / "bin\x1b[31m"
    odd.mkdir()
    monkeypatch.setenv("PATH", f"{odd}{os.pathsep}{os.environ['PATH']}")
    r = runner.invoke(walls, ["run", "--host-path", "--workdir", "/work", "--dry-run"])
    assert r.exit_code == 0 and "bin?[31m" in r.output and "\x1b" not in r.output
    monkeypatch.setattr(P, "doctor", lambda cfg, cwd: [(None, "PATH has /x/evil\x1b]0;title\x07/bin")])
    r = runner.invoke(walls, ["doctor"])
    assert "/x/evil?]0;title?/bin" in r.output and "\x1b" not in r.output and "\x07" not in r.output
    with pytest.raises(click.ClickException) as failed:
        cli_module._fail("no such folder: a\x1bb")
    assert failed.value.message == "no such folder: a?b"


def test_the_default_named_parent_is_the_pixi_folder(env):
    """`~/.pixi/bin` and an environment inside `~/.pixi` get their folder; `~/.cargo/bin` does not (plan C23)."""
    assert C.DEFAULTS["path"]["parents"] == ["~/.pixi"] and "path.parents" not in C.GLOBAL_ONLY_KEYS
    home = env["home"]
    for sub in (".pixi/bin", ".pixi/envs/tool/bin", ".cargo/bin"):
        (home / sub).mkdir(parents=True)
    (home / ".cargo" / "credentials.toml").write_text("token")
    environ = {"HOME": str(home), "PATH": os.pathsep.join(str(home / s) for s in
                                                          (".pixi/bin", ".pixi/envs/tool/bin", ".cargo/bin"))}
    L = _build(_at_work(), env["proj"], home, environ=environ)
    assert L.path_mounts == [str(home / ".pixi"), str(home / ".cargo/bin")]
    assert L.path_alone == [(str(home / ".cargo/bin"), str(home / ".cargo"))]
    assert not any(b.startswith(str(home / ".cargo") + ":") for b in _binds(L.argv))
    # a folder of its own for one walled folder: there the whole of it, elsewhere as before
    raw = {"mounts": {"workdir": "/work"},
           "folders": {C.folder_key(env["proj"]): {"path": {"parents": [str(home / ".cargo")]}}}}
    L = _build(C.effective(raw, env["proj"]), env["proj"], home, environ=environ)
    assert L.path_mounts == [str(home / ".pixi"), str(home / ".cargo")] and L.path_alone == []
    assert C.effective(raw, "/somewhere/else")["path"]["parents"] == ["~/.pixi"]
    assert C.effective(raw)["path"]["parents"] == ["~/.pixi"]


def test_the_note_on_path_folders_without_their_parent(env, monkeypatch):
    """Printed at a dry run, and once per folder at a start; doctor lists them."""
    from walls import cli as cli_module
    from walls import provision as P

    tool = env["tmp"] / "tool" / "bin"
    tool.mkdir(parents=True)
    monkeypatch.chdir(env["proj"])
    monkeypatch.setenv("PATH", f"{tool}{os.pathsep}/usr/bin")
    assert CliRunner().invoke(walls, ["config", "set", "mounts.workdir", "/work"]).exit_code == 0
    r = CliRunner().invoke(walls, ["run", "--host-path", "--dry-run"])
    assert "without the folder they lie in" in r.output and str(tool) in r.output
    assert "walls config add path.parents" in r.output
    L = _build(_at_work(), env["proj"], env["home"], environ={"HOME": str(env["home"]), "PATH": str(tool)})
    assert cli_module._first_time_told(L) is True and cli_module._first_time_told(L) is False
    L.path_alone.append(("/x/bin", "/x"))
    assert cli_module._first_time_told(L) is True
    out = CliRunner().invoke(walls, ["doctor"]).output
    assert f"walls config add path.parents {tool.parent} (--global" in out


def test_a_proxy_login_reaches_a_box_by_no_way(env):
    """Not through Apptainer's own pass-through, and not through shell.env_pass (plan C18a)."""
    secret = "http://user:hunter2@proxy:3128"
    environ = {"HOME": str(env["home"]), "PATH": "/usr/bin", "https_proxy": secret,
               "HTTP_PROXY": "http://proxy:3128"}
    L = _build(_at_work({"shell": {"env_pass": ["https_proxy", "HTTP_PROXY"]}}), env["proj"], env["home"],
               environ=environ, pass_env=True)
    assert not any("hunter2" in a for a in L.argv) and "hunter2" not in " ".join(L.env().values())
    assert "HTTP_PROXY=http://proxy:3128" in L.argv
    said = [w for w in L.warnings if "https_proxy" in w]
    assert len(said) == 1 and "login" in said[0] and "hunter2" not in said[0]
    plain = _build(_at_work(), env["proj"], env["home"], environ={"HOME": str(env["home"]), "PATH": "/usr/bin",
                                                                   "https_proxy": "http://proxy:3128"})
    assert plain.env()["https_proxy"] == "http://proxy:3128" and plain.warnings == []


def test_the_time_zone_of_the_host_goes_into_the_box(env, tmp_path):
    """From TZ, else from where /etc/localtime leads; only a plain zone name (plan C21)."""
    from walls.launch import time_zone

    zone = tmp_path / "usr/share/zoneinfo/Europe/Copenhagen"
    zone.parent.mkdir(parents=True)
    zone.write_text("")
    link = tmp_path / "localtime"
    link.symlink_to(zone)
    assert time_zone({"TZ": "America/New_York"}, str(link)) == "America/New_York"
    assert time_zone({}, str(link)) == "Europe/Copenhagen"
    assert time_zone({}, str(tmp_path / "none")) is None
    for odd in (":/etc/passwd", "/abs/path", "a,b", "Europe/../../x", "UTC0 x"):
        assert time_zone({"TZ": odd}, str(link)) is None
    L = _build(_at_work({"shell": {"env_pass": ["TZ"]}}), env["proj"], env["home"], pass_env=True,
               environ={"HOME": str(env["home"]), "PATH": "/usr/bin", "TZ": "Asia/Tokyo"})
    assert L.argv.count("TZ=Asia/Tokyo") == 1 and "TZ=Asia/Tokyo" in L.box_argv   # a job's box gets it too


def test_the_ubuntu_image_is_a_fixed_release():
    assert C.DEFAULTS["image"]["source"].endswith("/base:ubuntu26.04")


def test_the_elf_reader_is_bounded(tmp_path):
    """A box writes the files in a PATH folder of its own: a pipe, or a header that asks for gigabytes (plan C7)."""
    import struct as st
    import threading

    from walls import glibc as G

    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    done = []
    t = threading.Thread(target=lambda: done.append(G.required_glibc(fifo)), daemon=True)
    t.start()
    t.join(5)
    assert done == [None]                       # it did not wait for a writer

    def elf(shentsize: int, shnum: int) -> bytes:
        ident = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9)
        return ident + st.pack("<HHIQQQIHHHHHH", 2, 62, 1, 0, 0, 64, 0, 64, 0, 0, shentsize, shnum, 0)

    reads = []

    class Watched:
        def __init__(self, data): self.data, self.at = data, 0
        def read(self, n=-1):
            reads.append(n)
            out = self.data[self.at:self.at + n]
            self.at += len(out)
            return out
        def seek(self, at): self.at = at

    assert G._verneed_strings(Watched(elf(65535, 65535))) == b""    # an entry size no real file has
    assert G._verneed_strings(Watched(elf(256, 65535))) == b""      # a table of 16 MiB: over the bound
    assert max(reads) <= 48                                          # nothing but the header was read
    G._verneed_strings(Watched(elf(64, 2000)))                       # an ordinary table is read
    assert max(reads) == 64 * 2000
    assert G._MAX_SECTION_TABLE == 4 << 20 and G.MAX_PROGRAMS_PER_FOLDER == 20000
    # a real program is still read
    for cand in ("/usr/bin/ls", "/bin/ls"):
        if os.path.exists(cand):
            assert G.required_glibc(cand) is not None
            break


def test_a_program_named_like_a_helper_is_ended_with_the_box(tmp_path):
    """Found in plan B3: a box program called squashfuse outlived the stop where the box shares the host's processes."""
    import shutil
    import signal
    import subprocess
    import sys
    import time

    helper = tmp_path / "squashfuse"
    shutil.copy(shutil.which("sleep"), helper)
    box = tmp_path / "box.py"
    box.write_text("import subprocess, sys, time\n"
                   f"p = subprocess.Popen([{str(helper)!r}, '300'])\n"
                   f"open({str(tmp_path / 'pid')!r}, 'w').write(str(p.pid))\n"
                   "time.sleep(300)\n")
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    code = ("import sys; from walls.launch import supervise; "
            f"sys.exit(supervise([sys.executable, {str(box)!r}], grace=2))")
    walls_proc = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": src},
                                  stdin=subprocess.DEVNULL)
    pid = None
    try:
        for _ in range(100):
            if (tmp_path / "pid").exists() and (tmp_path / "pid").read_text():
                break
            time.sleep(0.1)
        pid = int((tmp_path / "pid").read_text())
        assert os.path.exists(f"/proc/{pid}")
        walls_proc.send_signal(signal.SIGTERM)
        assert walls_proc.wait(30) == 143
        state = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] if os.path.exists(f"/proc/{pid}") else "gone"
        assert state in ("gone", "Z")
    finally:
        walls_proc.kill()
        if pid:
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def test_the_launch_warning_uses_what_doctor_found(tmp_path, monkeypatch):
    """Plan C20: a launch reads no program files; it reuses doctor's list while image and PATH folders are unchanged."""
    from walls import glibc as G

    monkeypatch.setenv("WALLS_HOME", str(tmp_path / "home"))
    image = tmp_path / "img.sif"
    image.write_text("sif")
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    entries = [str(a), str(b)]
    assert G.remembered_programs(image, entries) is None
    general = G.launch_warning((2, 39), (2, 31), None)
    assert "host programs built for the newer one" in general
    G.remember_programs(image, entries, [(f"{a}/tool{n}", (2, 38)) for n in range(5)])
    known = G.remembered_programs(image, entries)
    assert known == (5, [f"{a}/tool0", f"{a}/tool1", f"{a}/tool2"])
    said = G.launch_warning((2, 39), (2, 31), known)
    assert "5 host program(s)" in said and f"{a}/tool0" in said
    G.remember_programs(image, entries, [])
    assert G.launch_warning((2, 39), (2, 31), G.remembered_programs(image, entries)) is None
    (a / "new-program").write_text("x")                      # the folder changed: not known any more
    os.utime(a, ns=(1, 1))
    assert G.remembered_programs(image, entries) is None
    G.remember_programs(image, entries, [])
    assert G.remembered_programs(image, [str(a)]) is None    # another PATH
    image.write_text("another image")
    assert G.remembered_programs(image, entries) is None
    assert G.image_glibc(image) is None                      # the other cache entries are still read as before


def _supervised(tmp_path, body):
    """Start `supervise` on a box (Python source *body*) in a process of its own; return it."""
    import subprocess
    import sys

    box = tmp_path / "box.py"
    box.write_text(body)
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    code = ("import sys; from walls.launch import supervise; "
            f"sys.exit(supervise([sys.executable, {str(box)!r}], grace=2))")
    return subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": src},
                            stdin=subprocess.DEVNULL)


def _alive(pid):
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_the_guard_ends_the_box_when_walls_is_killed(tmp_path):
    """Plan C12 (D10): KILL tells walls nothing, so a guard beside it ends the box."""
    import time

    body = ("import os, subprocess, time\n"
            "p = subprocess.Popen(['sleep', '300'])\n"
            f"open({str(tmp_path / 'pids')!r}, 'w').write(f'{{os.getpid()}} {{p.pid}}')\n"
            "time.sleep(300)\n")
    walls_proc = _supervised(tmp_path, body)
    pids = []
    try:
        for _ in range(100):
            if (tmp_path / "pids").exists() and len((tmp_path / "pids").read_text().split()) == 2:
                break
            time.sleep(0.1)
        pids = [int(p) for p in (tmp_path / "pids").read_text().split()]
        assert all(_alive(p) for p in pids)
        walls_proc.kill()
        walls_proc.wait()
        for _ in range(150):
            if not any(_alive(p) for p in pids):
                break
            time.sleep(0.1)
        assert not any(_alive(p) for p in pids)
    finally:
        walls_proc.kill()
        for p in pids:
            try:
                os.kill(p, 9)
            except OSError:
                pass


def test_the_guard_does_nothing_after_a_normal_end(tmp_path):
    import time

    marker = tmp_path / "later"
    child = f"import time; time.sleep(4); open({str(marker)!r}, 'w').write('x')"
    body = ("import subprocess, sys\n"
            f"subprocess.Popen([sys.executable, '-c', {child!r}], start_new_session=True)\n")
    walls_proc = _supervised(tmp_path, body)
    assert walls_proc.wait(30) == 0
    for _ in range(80):                       # a daemon the box left is not the guard's business after "done"
        if marker.exists():
            break
        time.sleep(0.1)
    assert marker.exists()


def test_doctor_a_skipped_path_folder_is_a_note_not_a_failure(env, monkeypatch):
    """~/.local/bin on the host PATH is left out on an ordinary setup: nothing is wrong with it."""
    from walls import provision as P
    real = P.build_command

    def build(*args, **kw):
        launch = real(*args, **kw)
        launch.warnings.append("host PATH: skipped /home/u/.local/bin: it would hide .local in the box home")
        launch.warnings.append("another warning of the launch")
        return launch

    monkeypatch.setattr(P, "build_command", build)
    monkeypatch.chdir(env["proj"])
    # the test folder is under /tmp, which cannot be mounted at its own path
    assert CliRunner().invoke(walls, ["config", "set", "mounts.workdir", "/work", "--global"]).exit_code == 0
    lines = CliRunner().invoke(walls, ["doctor"]).output.splitlines()
    (skipped,) = [line for line in lines if "skipped /home/u/.local/bin" in line]
    (other,) = [line for line in lines if "another warning of the launch" in line]
    assert "FAIL" not in skipped and "FAIL" in other


def test_an_installer_that_installed_nothing_is_not_a_success(env, monkeypatch):
    """A refused download gave bash nothing to run, and walls said "installed"."""
    from walls import provision as P
    from walls.launch import NO_PRIVATE_PID_RELAY, RELAY_SHARED_PID

    assert P.INSTALL_SCRIPT.startswith("set -o pipefail;") and "exit $rc" in P.INSTALL_SCRIPT
    monkeypatch.setattr(P, "install_claude", lambda cfg: 0)          # ended well, wrote nothing
    r = CliRunner().invoke(walls, ["claude", "install"])
    assert r.exit_code != 0 and "Claude Code is not there" in r.output and "is installed at" not in r.output
    # the refusals of a box with a limited network name the compute node and no way around
    for text in (NO_PRIVATE_PID_RELAY, RELAY_SHARED_PID):
        assert "srun --pty walls" in text and "'host'" not in text and "private_pid false --global" not in text
    assert "--no-private-pid'" not in NO_PRIVATE_PID_RELAY

