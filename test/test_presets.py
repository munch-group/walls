"""Presets of hosts and the commands over them: walls net allow, remove, list, log --summary."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import presets as PR
from walls import relay as R
from walls.cli import walls


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    return {"home": home, "proj": proj}


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(walls, list(args), input=input)


def allowed() -> list:
    """The list for boxes of the current folder: what is written for it and for all folders."""
    return C.effective(C.load_raw(), Path.cwd())["network"]["allow"]


def test_the_presets_are_entries_of_the_list_and_hold_no_upload_host() -> None:
    assert list(PR.PRESETS) == ["claude", "python", "conda", "literature", "sequences", "pathways", "connectors"]
    every = [e for p in PR.PRESETS.values() for e in p.entries]
    for name, preset in PR.PRESETS.items():
        assert preset.label and preset.opens.endswith(".") and preset.entries
        assert list(preset.entries) == sorted(preset.entries)
        for entry in preset.entries:
            assert R.check_entry(entry) == entry and entry.endswith(":443"), entry
            PR.entry_for(entry)                                      # a name, port 443: what the command takes too
    # hosts whose purpose is to take uploads, or that anyone can receive data on, are in no preset
    for host in ("upload.pypi.org", "api.anaconda.org", "anaconda.org", "prefix.dev", "gist.github.com",
                 "uploads.github.com", "storage.googleapis.com", "objects.githubusercontent.com",
                 "zenodo.org", "figshare.com", "osf.io", "datadryad.org", "s3.amazonaws.com",
                 "1000genomes.s3.amazonaws.com", "submit.ncbi.nlm.nih.gov", "rest.kegg.jp", "api.indra.bio"):
        assert f"{host}:443" not in every, host
    # storage where anyone can rent a part: the host name of a connection reaches every bucket
    assert not [e for e in every if "amazonaws.com" in e or "googleapis.com" in e or "cloudfront.net" in e]
    assert [n for n, p in PR.PRESETS.items() if p.sends] == ["connectors"]
    assert not [e for e in every if "github" in e] and "walls push" in PR.danger("github.com:443")
    assert PR.OPTIONAL <= set(PR.PRESETS["claude"].entries)
    assert all(len(p.label) <= 54 for p in PR.PRESETS.values())
    assert len(PR.PRESETS["pathways"].label) <= 54                   # no wider than the widest label before it
    assert not set(PR.NOT_NEEDED) & set(every) and not set(PR.RETIRED) & set(every)


def test_what_net_allow_takes_as_a_host() -> None:
    assert PR.entry_for("Example.ORG.") == "example.org:443" and PR.entry_for("example.org:443") == "example.org:443"
    for bad, why in (("127.0.0.1", "an address, not a name"), ("127.0.0.1:8888", "an address, not a name"), ("[::1]:443", "an address, not a name"),
                     ("10.1.2.3:443", "an address, not a name"), ("example.org:22", "not port 443"),
                     ("example.org:80", "not port 443"), ("*.example.org", "neither a preset nor a host name"), ("a b", "neither a preset nor a host name"),
                     ("https://example.org", "neither a preset nor a host name"), ("", "neither a preset nor a host name")):
        with pytest.raises(PR.PresetError, match=why):
            PR.entry_for(bad)
    # the refusal of an address names the command that does take it, but nothing to copy without a thought
    with pytest.raises(PR.PresetError, match="goes on the list with 'walls config add network.allow', when you know"):
        PR.entry_for("127.0.0.1:8888")


def test_allow_list_and_remove(env: dict) -> None:
    out = run("net", "allow", "python")
    assert out.exit_code == 0, out.output
    assert "pypi.org:443" in out.output and "Python packages" in out.output
    assert "is not limited now (apptainer.network is 'host'), so this list has no effect" in out.output
    assert allowed() == ["files.pythonhosted.org:443", "pypi.org:443"]
    assert run("config", "set", "apptainer.network", "relay", "--global").exit_code == 0
    again = run("net", "allow", "python", "conda")
    assert "(on the list already)" in again.output and "claude --continue" in again.output
    assert set(allowed()) == set(PR.PRESETS["python"].entries) | set(PR.PRESETS["conda"].entries)
    assert "Nothing to add." in run("net", "allow", "python").output

    shown = run("net", "list").output
    assert "only the hosts below" in shown and "python (Python packages (PyPI))" in shown and "conda (" in shown
    assert "Not on the list: claude, literature" in shown and "github" not in shown and "in no preset" not in shown
    every = run("net", "list", "--presets").output
    assert "github" not in every.lower()
    assert "python: Python packages (PyPI)  [on the list]" in every

    gone = run("net", "remove", "python")
    assert "removed from network.allow for " in gone.output and ": files.pythonhosted.org:443, pypi.org:443" in gone.output
    assert set(allowed()) == set(PR.PRESETS["conda"].entries)
    assert "is not on the list" in run("net", "remove", "pypi.org").output
    assert run("net", "remove", "no such thing").exit_code != 0


def test_what_is_asked_for_before_it_is_allowed(env: dict) -> None:
    # a host that data can be sent to: asked, default no
    no = run("net", "allow", "github.com", input="\n")
    assert no.exit_code != 0 and "Allow it?" in no.output and "Every box started in" in no.output and allowed() == []
    assert "anything Claude can read could be uploaded through it" in no.output
    yes = run("net", "allow", "github.com", input="y\n")
    assert yes.exit_code == 0 and "github.com:443" in allowed()
    # a host walls does not know: said so, asked, default no
    no = run("net", "allow", "paste.example", input="n\n")
    assert no.exit_code != 0 and "not known to walls: anything Claude can read could be sent there" in no.output
    assert "paste.example:443" not in allowed()
    assert run("net", "allow", "paste.example", "--yes").exit_code == 0 and "paste.example:443" in allowed()
    assert "in no preset (added by hand):\n    github.com:443\n    paste.example:443" in run("net", "list").output
    # a host of a preset alone: no question, it is a download host
    assert run("net", "allow", "pypi.org").exit_code == 0 and "pypi.org:443" in allowed()
    assert "python (Python packages (PyPI)): only part of it" in run("net", "list").output
    # never taken: an address, another port
    for bad in ("127.0.0.1:8888", "example.org:22"):
        refused = run("net", "allow", bad, "--yes")
        assert refused.exit_code != 0 and bad not in " ".join(allowed())


def test_removing_a_preset_leaves_what_another_holds(env: dict, monkeypatch) -> None:
    both = dict(PR.PRESETS)
    both["mirror"] = PR.Preset("A mirror", "Downloads.", ("mirror.example:443", "pypi.org:443"))
    monkeypatch.setattr(PR, "PRESETS", both)
    assert run("net", "allow", "python", "mirror", "--yes").exit_code == 0
    out = run("net", "remove", "python")
    assert "pypi.org:443 stays: another preset on the list holds it" in out.output
    assert "pypi.org:443" in allowed() and "files.pythonhosted.org:443" not in allowed()
    monkeypatch.setattr(PR, "RETIRED", {"mirror.example:443": ("mirror", "9.9", "the site closed")})
    assert "mirror.example:443 is no longer in the preset 'mirror' (since 9.9: the site closed)" in run("net", "list").output


def test_the_summary_of_what_was_refused_offers_presets_only(env: dict) -> None:
    log = R.log_path()
    log.parent.mkdir(parents=True)
    work = str(env["home"] / ".walls/work/_walls-admin-proj-1234")
    rows = [("pypi.org:443", 403, "/p"), ("pypi.org:443", 403, "/q"), ("api.anthropic.com.evil.example:443", 403, "/p"),
            ("127.0.0.1:8888", 403, "/p"), ("example.org:22", 403, "/p"), ("gone.example:443", 502, "/p"),
            ("public.telemetry.anaconda.com:443", 403, "/p"), ("registry.npmjs.org:443", 403, work),
            ("", 405, "/p"), ("not a target \x1b]0;x\x07", 403, "/p"), ("github.com:443", 403, "/p"),
            ("a" * 60 + ".example:443", 403, "/p")]
    with open(log, "w") as fh:
        for target, status, folder in rows:
            fh.write(json.dumps({"time": "t", "folder": folder, "target": target, "status": status,
                                     "reason": R.NOT_LISTED if status == 403 else "r"}) + "\n")
        fh.write("not json\n")
    out = run("net", "log", "--summary").output
    lines = out.splitlines()
    assert "Claude can be misled by text it reads" in lines[0]
    targets = [ln.split()[0] for ln in lines if ln.startswith("  ")]
    assert targets == sorted(targets) and len(targets) == 8          # by name, each once; the 502, 405 and junk are not there
    assert "gone.example" not in out and "\x1b" not in out and "not a target" not in out
    said = {ln.split()[0]: ln for ln in lines if ln.startswith("  ")}
    assert "in the preset 'python'" in said["pypi.org:443"]
    assert "not known to walls" in said["api.anthropic.com.evil.example:443"]
    assert "an IP address" in said["127.0.0.1:8888"] and "port 22" in said["example.org:22"]
    assert "not needed" in said["public.telemetry.anaconda.com:443"]
    assert "[asked for while installing or updating Claude Code]" in said["registry.npmjs.org:443"]
    assert "a" * 60 + ".example:443" in out                          # a long name is shown whole
    # a command is named for presets, and for nothing a box chose
    commands = [ln for ln in lines if "walls net allow" in ln]
    assert len(commands) == 2 and commands[0].startswith("To allow the preset '")
    assert "walls net allow HOST" in commands[1] and "evil.example" not in commands[1]      # fixed words only
    assert "conda (r-NAME, bioconductor-NAME)" in out and "outside the box" in lines[-1]
    assert "walls net allow python " in commands[0]
    assert "evil.example" not in " ".join(commands) and "127.0.0.1" not in " ".join(commands)
    assert run("net", "allow", "python").exit_code == 0
    assert "on the list now" in run("net", "log", "--summary").output


def test_the_summary_does_not_offer_github_while_it_is_read_only(env: dict) -> None:
    log = R.log_path()
    log.parent.mkdir(parents=True)
    rows = [("github.com:443", R.NOT_LISTED), ("gist.github.com:443", R.NOT_LISTED),
            ("cafe.github.com:443", R.NOT_LISTED),
            ("raw.githubusercontent.com:443", R.NOT_LISTED), ("pypi.org:443", R.NOT_LISTED),
            ("api.github.com:443", "/user/repos: POST on api.github.com is not passed on: only reading is")]
    log.write_text("".join(json.dumps({"time": "t", "folder": "/p", "target": t, "status": 403, "reason": why}) + "\n"
                           for t, why in rows))
    out = run("net", "log", "--summary").output
    assert "walls net allow github" not in out and "walls config set github.read public" in out and "refused 1 request(s)" in out
    refused = run("config", "set", "github.read", "own")
    assert refused.exit_code != 0 and "'relay'" in refused.output               # the network is not limited yet
    assert run("config", "set", "apptainer.network", "relay").exit_code == 0
    assert run("config", "set", "github.read", "own").exit_code == 0
    out = run("net", "log", "--summary").output
    assert "walls net allow github" not in out and "walls net allow python " in out
    said = {ln.split()[0]: ln for ln in out.splitlines() if ln.startswith("  ")}
    assert "may not be on the list" in said["github.com:443"] and "may not be on the list" in said["gist.github.com:443"]
    assert "not needed" in said["cafe.github.com:443"]
    assert "need not be on the list" in said["raw.githubusercontent.com:443"] and "refused 1 request(s)" in out


def test_a_change_of_the_mode_says_what_it_gives(env: dict) -> None:
    from walls import settings as S

    modes = ("public", "own", "list")
    assert all(S.loosens("github.read", a, b) for a in ("off", *modes) for b in modes if a != b)
    assert not any(S.loosens("github.read", a, "off") or S.loosens("github.read", a, a) for a in ("off", *modes))
    said = " ".join(run("config", "set", "github.read", "public").output.split())
    assert "code from any public GitHub repository" in said and "relay only, which is not set" in said
    run("config", "set", "apptainer.network", "relay")
    said = " ".join(run("config", "set", "github.read", "list").output.split())
    assert "with your GitHub login" in said and "not set" not in said
    assert "From the next start on" not in run("config", "set", "github.read", "off").output


# --- walls setup: how much of the network ------------------------------------------

@pytest.fixture
def no_box(monkeypatch):
    """Setup without an image or an installer: only what it writes is looked at."""
    from walls import cli

    monkeypatch.setattr(cli, "private_pid_supported", lambda: True)
    return lambda *args, input=None, terminal=False: (
        monkeypatch.setattr(cli, "_at_terminal", lambda: terminal),
        run("setup", "--no-image", "--no-claude", *args, input=input))[1]


def network() -> tuple:
    cfg = C.effective(C.load_raw(), Path.cwd())
    return cfg["apptainer"]["network"], cfg["network"]["allow"]


def test_a_new_setup_is_limited_without_being_asked(env: dict, no_box) -> None:
    out = no_box("--yes")
    assert out.exit_code == 0, out.output
    mode, allow = network()
    assert mode == "relay" and set(allow) == {e for n in ("claude", "python", "conda") for e in PR.PRESETS[n].entries}
    assert "github.com:443" not in allow and "Claude reaches only Claude Code itself, Python packages" in out.output and "walls net log --summary" in out.output
    assert "apptainer" in C.load_raw() and "How much" not in out.output
    again = no_box("--yes")                                          # chosen now: not touched, not mentioned
    assert network() == (mode, allow) and "network" not in again.output.lower().replace("no network", "")


def test_a_person_is_asked_once_and_told_about_github(env: dict, no_box) -> None:
    out = no_box(input="\n", terminal=True)                          # the default; GitHub takes no question
    assert out.exit_code == 0, out.output
    assert "How much of the network may Claude use in a box?" in out.output
    assert "3." not in out.output.split("Choose")[0]                 # no limits is not offered to a new setup
    assert "walls config set github.read public --global" in out.output and "net allow github" not in out.output
    assert "walls push" in out.output and "walls run -- claude" in out.output.split("Done.")[1]
    mode, allow = network()
    assert mode == "relay" and "pypi.org:443" in allow and "github.com:443" not in allow
    assert "How much" not in no_box(terminal=True).output            # not asked again


def test_the_choices(env: dict, no_box) -> None:
    out = no_box(input="1\n", terminal=True)
    mode, allow = network()
    assert mode == "relay" and set(allow) == set(PR.PRESETS["claude"].entries), out.output
    # the flag says it outright, also later and without a person
    assert no_box("--network", "packages").exit_code == 0 and "pypi.org:443" in network()[1]
    assert no_box("--network", "all").exit_code == 0 and network()[0] == "host"
    assert "no limits" in no_box("--network", "all").output
    assert no_box("--network", "everything").exit_code != 0


def test_an_earlier_setup_is_asked_with_keep_as_the_default_and_not_changed_unasked(env: dict, no_box,
                                                                                     monkeypatch) -> None:
    assert run("config", "set", "mounts.workdir", "/work", "--global").exit_code == 0      # a file, no network key
    quiet = no_box("--yes")
    assert "was never chosen" in quiet.output and "Left as it is" in quiet.output
    assert "apptainer" not in C.load_raw() and network()[0] == "host"
    kept = no_box(input="\n", terminal=True)
    assert "3. No limits" in kept.output and "This is how it is now" in kept.output
    assert network()[0] == "host" and C.load_raw()["apptainer"]["network"] == "host"      # chosen now, in writing
    assert "How much" not in no_box(terminal=True).output
    # and a start says one line while it is unset
    monkeypatch.setattr("walls.launch.find_apptainer", lambda cfg, *a, **k: "/usr/bin/apptainer")       # also where there is none
    monkeypatch.setattr("walls.cli.execute", lambda *a, **k: 0)
    assert run("config", "unset", "apptainer.network", "--global").exit_code == 0
    assert "was never chosen" in run("run", "--workdir", "/work", "--", "true").output
    assert "was never chosen" not in run("run", "--workdir", "/work", "--dry-run").output


def test_setup_installs_under_the_relay_and_says_where_to_go_on_a_front_end(env: dict, monkeypatch) -> None:
    from walls import cli, images as IM, provision as P

    image = env["home"] / ".walls/images/ubuntu.sif"
    image.parent.mkdir(parents=True)
    image.write_text("")
    started, ran = [], []
    monkeypatch.setattr(cli, "_at_terminal", lambda: False)
    monkeypatch.setattr(cli, "_start_relay", lambda cfg, cwd, build, dry: started.append(
        list(cfg["network"]["allow"])) or {"net_bin": "/n/bin", "net_run": "/n/run"})
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: ran.append(kw) or 0)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(ran))
    monkeypatch.setattr(cli, "private_pid_supported", lambda: False)             # a front end
    out = run("setup", "--yes")
    # said before anything is asked or written, and the setup is still a new one afterwards
    assert out.exit_code != 0 and "srun --pty walls setup" in out.output and not ran and not started
    assert not C.config_path().exists() and "How much" not in out.output and "Pull" not in out.output
    assert "Nothing was set up." in out.output and "created" not in out.output and not (env["home"] / ".walls/homes").exists()
    assert run("setup", "--network", "own").exit_code != 0 and not C.config_path().exists()
    monkeypatch.setattr(cli, "private_pid_supported", lambda: True)              # a compute node
    flag = run("setup", "--yes", "--no-private-pid")
    assert flag.exit_code != 0 and "would share the host's" in flag.output and "does not let" not in flag.output
    assert not C.config_path().exists()
    out = run("setup", "--yes")
    assert out.exit_code == 0 and not ran and not started, out.output             # installed in a folder, not by setup
    C.save_raw({**C.load_raw(), "mounts": {"workdir": "/work"}})
    out = run("claude", "install")
    assert out.exit_code == 0 and ran == [{"net_bin": "/n/bin", "net_run": "/n/run"}], out.output
    assert set(PR.PRESETS["claude"].entries) <= set(started[0]) and "Let this one box" not in out.output
    assert "Claude Code is installed at" in out.output


def test_every_subcommand_named_in_a_text_or_a_page_exists() -> None:
    """'walls net allow', 'walls config add' and the like, wherever walls or its pages name them."""
    import re

    root = Path(__file__).parent.parent
    files = [*sorted((root / "src/walls").glob("*.py")), root / "docs/pages/overview.qmd",
             root / "docs/pages/technical.md", root / "README.md"]
    groups = {name: set(command.commands) for name, command in walls.commands.items() if hasattr(command, "commands")}
    assert {"net", "config", "slurm", "claude", "image"} <= set(groups)
    seen = set()
    for path in files:
        for group, sub in re.findall(r"\bwalls (" + "|".join(groups) + r") ([a-z][a-z-]*)\b", path.read_text()):
            seen.add((group, sub))
            assert sub in groups[group], f"{path.name}: walls {group} {sub}"
    assert {("net", "allow"), ("net", "remove"), ("net", "list"), ("net", "log"), ("config", "set"),
            ("claude", "install")} <= seen


def test_a_setup_left_at_the_question_is_still_new(env: dict, no_box, monkeypatch) -> None:
    import click

    def gone(*args, **kw):                                           # Ctrl-C, or the terminal is gone
        raise click.Abort()

    with monkeypatch.context() as m:
        m.setattr(click, "prompt", gone)
        out = no_box(terminal=True)
    assert out.exit_code != 0 and "How much" in out.output and not C.config_path().exists()
    again = no_box(input="\n\n", terminal=True)
    assert "3." not in again.output.split("Choose")[0] and network()[0] == "relay"
    assert C.load_raw()["image"]["default"]


def test_an_earlier_setup_on_a_front_end_is_told_and_not_asked(env: dict, no_box, monkeypatch) -> None:
    from walls import cli

    assert run("config", "set", "mounts.workdir", "/work", "--global").exit_code == 0
    monkeypatch.setattr(cli, "private_pid_supported", lambda: False)
    out = no_box(terminal=True)
    assert out.exit_code == 0 and "srun --pty walls setup" in out.output and "How much" not in out.output
    assert network()[0] == "host" and "apptainer" not in C.load_raw()


def test_a_single_host_that_takes_uploads_is_asked_for(env: dict) -> None:
    out = run("net", "allow", "github.com", input="\n")
    assert out.exit_code != 0 and "Allow it?" in out.output and network()[1] == []
    assert run("net", "allow", "pypi.org").exit_code == 0 and network()[1] == ["pypi.org:443"]


def test_names_that_are_no_full_host_names_are_not_taken() -> None:
    for name in ("localhost", "login1", "0x7f.1", "0x7f000001", "10.example.1", "a.0x10.b"):
        with pytest.raises(PR.PresetError):
            PR.entry_for(name)
    assert PR.entry_for("Example.ORG.") == "example.org:443"
    assert PR.resolve([" python "]) == (["python"], [])


def test_github_is_no_preset(env: dict) -> None:
    out = run("net", "allow", "GitHub", "--yes")
    assert out.exit_code != 0 and "github.read public" in out.output and "walls push" in out.output and allowed() == []
    assert run("net", "allow", "raw.githubusercontent.com", input="n\n").exit_code != 0         # asked too
    assert PR.describe("raw.githubusercontent.com:443") == (
        "GitHub: read it with github.read, without this host on the list", None)
    assert PR.danger("pypi.org:443") == PR.PRESETS["python"].danger and "x.example" in PR.danger("x.example:443")


def test_an_entry_typed_in_another_form_is_the_same_entry(env: dict) -> None:
    for entry in ["Pypi.org:443", "files.pythonhosted.org:443"]:
        assert run("config", "add", "network.allow", entry, "--global").exit_code == 0
    assert PR.normal(["Pypi.org:443", "pypi.org:443"]) == ["pypi.org:443"]
    listed = run("net", "list").output
    assert "python (" in listed and "only part of it" not in listed
    out = run("net", "remove", "python")           # from the folder: what is for all folders stays, and is named
    assert out.exit_code == 0 and len(network()[1]) == 2 and "walls net remove pypi.org:443 --global" in out.output
    out = run("net", "remove", "python", "--global")
    assert out.exit_code == 0 and network()[1] == [], out.output
    assert run("config", "add", "network.allow", "PyPI.org:443").exit_code == 0          # the folder's own
    assert run("net", "remove", "pypi.org").exit_code == 0 and network()[1] == []


def test_the_summary_is_about_the_list_only_and_the_installer_mark_about_known_hosts(env: dict) -> None:
    import json

    from walls import provision as P, relay as R

    admin = C.folder_key(str(P.admin_dir(C.effective(C.load_raw(), None))))
    log = R.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    rows = [("registry.npmjs.org:443", R.NOT_LISTED, admin), ("planted.example:443", R.NOT_LISTED, admin),
            ("other.example:443", R.NOT_LISTED, "/x/_walls-admin"),
            ("inside.example:443", "the name leads to an address the relay does not connect to", "/x")]
    log.write_text("".join(json.dumps({"time": "2026-12-12T10:00:00", "folder": f, "target": t, "status": 403,
                                       "reason": r}) + "\n" for t, r, f in rows))
    lines = {ln.split()[0]: ln for ln in run("net", "log", "--summary").output.splitlines() if ln.startswith("  ")}
    assert "installing or updating" in lines["registry.npmjs.org:443"]
    assert "installing or updating" not in lines["planted.example:443"]
    assert "installing or updating" not in lines["other.example:443"]
    assert "inside.example:443" not in lines
    from walls import cli
    assert cli._refused_since("2026-12-12T09:00:00", admin) == ["registry.npmjs.org:443", "planted.example:443"]
    assert cli._refused_since("2026-12-12T11:00:00", admin) == []


def test_every_option_named_with_a_command_exists() -> None:
    """'walls net log --summary', 'walls setup --network packages' and the like."""
    import re

    root = Path(__file__).parent.parent
    files = [*sorted((root / "src/walls").glob("*.py")), root / "docs/pages/overview.qmd",
             root / "docs/pages/technical.md", root / "README.md"]
    seen = set()
    for path in files:
        for words, option in re.findall(r"\bwalls ((?:[a-z][a-z-]* ){1,2})(?:[A-Z|.:a-z0-9]+ )?(--[a-z][a-z-]*)", path.read_text()):
            command, path_taken = walls, []
            for word in words.split():
                sub = getattr(command, "commands", {}).get(word)
                if sub is None:
                    break
                command, path_taken = sub, path_taken + [word]
            if not path_taken or hasattr(command, "commands"):
                continue                                             # prose, or a group: nothing to hold against
            if option == "--help":
                continue
            options = {o for p in command.params for o in [*p.opts, *p.secondary_opts]}
            assert option in options, f"{path.name}: walls {' '.join(path_taken)} {option}"
            seen.add((" ".join(path_taken), option))
    assert {("net log", "--summary"), ("net list", "--presets"), ("setup", "--network"),
            ("claude install", "--with-network")} <= seen, seen


def test_a_misspelled_preset_is_helped_and_given_no_command_to_copy() -> None:
    with pytest.raises(PR.PresetError) as said:
        PR.entry_for("pyton")
    text = str(said.value)
    assert "'pyton' is neither a preset nor a host name" in text and "did you mean python?" in text
    assert "claude, python, conda, literature" in text and "pyton:443" not in text and "--global" not in text



def test_a_folder_has_hosts_of_its_own_on_top_of_those_for_all_folders(env: dict, tmp_path: Path) -> None:
    """'walls net allow' is for boxes of the current folder; --global for all. A folder's hosts add."""
    other = tmp_path / "shared" / "other"
    other.mkdir()
    assert run("net", "allow", "claude", "--global").exit_code == 0
    out = run("net", "allow", "python")
    assert out.exit_code == 0 and f"added to network.allow for {env['proj']}" in out.output
    everywhere = C.effective(C.load_raw(), None)["network"]["allow"]
    assert everywhere == list(PR.PRESETS["claude"].entries)
    assert set(allowed()) == set(PR.PRESETS["claude"].entries) | set(PR.PRESETS["python"].entries)
    assert C.effective(C.load_raw(), other)["network"]["allow"] == everywhere        # not for another folder
    assert "pypi.org:443" in run("net", "list").output
    # removing from the folder leaves what is for all folders, and names the command for it
    out = run("net", "remove", "python", "claude")
    assert "removed from network.allow for " in out.output and "pypi.org:443" in out.output
    assert "api.anthropic.com:443 stays: it is allowed for all folders" in out.output
    assert "walls net remove api.anthropic.com:443 --global" in out.output and allowed() == everywhere
    # the kind of network of one folder
    assert run("config", "set", "apptainer.network", "relay").exit_code == 0
    assert C.effective(C.load_raw(), None)["apptainer"]["network"] == "host"
    assert C.effective(C.load_raw(), other)["apptainer"]["network"] == "host"
    assert C.effective(C.load_raw(), env["proj"])["apptainer"]["network"] == "relay"
