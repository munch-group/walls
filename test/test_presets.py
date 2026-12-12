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
    return C.effective(C.load_raw(), None)["network"]["allow"]


def test_the_presets_are_entries_of_the_list_and_hold_no_upload_host() -> None:
    assert list(PR.PRESETS) == ["claude", "python", "conda", "github"]
    every = [e for p in PR.PRESETS.values() for e in p.entries]
    for name, preset in PR.PRESETS.items():
        assert preset.label and preset.opens.endswith(".") and preset.entries
        assert list(preset.entries) == sorted(preset.entries)
        for entry in preset.entries:
            assert R.check_entry(entry) == entry and entry.endswith(":443"), entry
            PR.entry_for(entry)                                      # a name, port 443: what the command takes too
    # hosts whose purpose is to take uploads, or that anyone can receive data on, are in no preset
    for host in ("upload.pypi.org", "api.anaconda.org", "anaconda.org", "prefix.dev", "gist.github.com",
                 "uploads.github.com", "storage.googleapis.com", "objects.githubusercontent.com"):
        assert f"{host}:443" not in every, host
    assert [n for n, p in PR.PRESETS.items() if p.sends] == ["github"]
    assert "upload" in PR.PRESETS["github"].opens and "walls push" in PR.PRESETS["github"].opens
    assert not set(PR.NOT_NEEDED) & set(every) and not set(PR.RETIRED) & set(every)


def test_what_net_allow_takes_as_a_host() -> None:
    assert PR.entry_for("Example.ORG.") == "example.org:443" and PR.entry_for("example.org:443") == "example.org:443"
    for bad, why in (("127.0.0.1", "IP address"), ("127.0.0.1:8888", "IP address"), ("[::1]:443", "IP address"),
                     ("10.1.2.3:443", "IP address"), ("example.org:22", "not port 443"),
                     ("example.org:80", "not port 443"), ("*.example.org", "not a host"), ("a b", "not a host"),
                     ("https://example.org", "not a host"), ("", "not a host")):
        with pytest.raises(PR.PresetError, match=why):
            PR.entry_for(bad)
    # the refusal of an address names the command that does take it, so it is a decision and not a dead end
    with pytest.raises(PR.PresetError, match="walls config add network.allow 127.0.0.1:8888 --global"):
        PR.entry_for("127.0.0.1:8888")


def test_allow_list_and_remove(env: dict) -> None:
    out = run("net", "allow", "python")
    assert out.exit_code == 0, out.output
    assert "pypi.org:443" in out.output and "Python packages" in out.output
    assert "apptainer.network is 'host', so the list counts for nothing now" in out.output
    assert allowed() == ["files.pythonhosted.org:443", "pypi.org:443"]
    assert run("config", "set", "apptainer.network", "relay", "--global").exit_code == 0
    again = run("net", "allow", "python", "conda")
    assert "(on the list already)" in again.output and "claude --continue" in again.output
    assert set(allowed()) == set(PR.PRESETS["python"].entries) | set(PR.PRESETS["conda"].entries)
    assert "Nothing to add." in run("net", "allow", "python").output

    shown = run("net", "list").output
    assert "only the hosts below" in shown and "python (Python packages (PyPI))" in shown and "conda (" in shown
    assert "Not on the list: claude, github" in shown and "in no preset" not in shown
    every = run("net", "list", "--presets").output
    assert "github: GitHub: download, and upload  [not on the list]" in every and "walls net allow github" in every
    assert "python: Python packages (PyPI)  [on the list]" in every

    gone = run("net", "remove", "python")
    assert "removed from network.allow (global): files.pythonhosted.org:443, pypi.org:443" in gone.output
    assert set(allowed()) == set(PR.PRESETS["conda"].entries)
    assert "is not on the list" in run("net", "remove", "pypi.org").output
    assert run("net", "remove", "no such thing").exit_code != 0


def test_what_is_asked_for_before_it_is_allowed(env: dict) -> None:
    # a preset that data can be sent to: asked, default no
    no = run("net", "allow", "github", input="\n")
    assert no.exit_code != 0 and "Allow it?" in no.output and "every folder" in no.output and allowed() == []
    assert "could be uploaded to any GitHub account" in no.output
    yes = run("net", "allow", "github", input="y\n")
    assert yes.exit_code == 0 and "github.com:443" in allowed()
    # a host walls does not know: said so, asked, default no
    no = run("net", "allow", "paste.example", input="n\n")
    assert no.exit_code != 0 and "not known to walls: anything Claude can read could be sent there" in no.output
    assert "paste.example:443" not in allowed()
    assert run("net", "allow", "paste.example", "--yes").exit_code == 0 and "paste.example:443" in allowed()
    assert "in no preset (added by hand):\n    paste.example:443" in run("net", "list").output
    # a host of a preset alone: no question, it is a download host
    assert run("net", "allow", "pypi.org").exit_code == 0 and "pypi.org:443" in allowed()
    assert "python (Python packages (PyPI)): only part of it" in run("net", "list").output
    # never taken: an address, another port
    for bad in ("127.0.0.1:8888", "example.org:22"):
        refused = run("net", "allow", bad, "--yes")
        assert refused.exit_code != 0 and bad not in " ".join(allowed())


def test_removing_a_preset_leaves_what_another_holds(env: dict, monkeypatch) -> None:
    both = dict(PR.PRESETS)
    both["mirror"] = PR.Preset("A mirror", "Downloads.", ("github.com:443", "mirror.example:443"))
    monkeypatch.setattr(PR, "PRESETS", both)
    assert run("net", "allow", "github", "mirror", "--yes").exit_code == 0
    out = run("net", "remove", "github")
    assert "github.com:443 stays: another preset on the list holds it" in out.output
    assert "github.com:443" in allowed() and "api.github.com:443" not in allowed()
    monkeypatch.setattr(PR, "RETIRED", {"mirror.example:443": ("mirror", "9.9", "the site closed")})
    assert "mirror.example:443 is no longer in the preset 'mirror' (since 9.9: the site closed)" in run("net", "list").output


def test_the_summary_of_what_was_refused_offers_presets_only(env: dict) -> None:
    log = R.log_path()
    log.parent.mkdir(parents=True)
    work = str(env["home"] / ".walls/work/_walls-admin")
    rows = [("pypi.org:443", 403, "/p"), ("pypi.org:443", 403, "/q"), ("api.anthropic.com.evil.example:443", 403, "/p"),
            ("127.0.0.1:8888", 403, "/p"), ("example.org:22", 403, "/p"), ("gone.example:443", 502, "/p"),
            ("public.telemetry.anaconda.com:443", 403, "/p"), ("registry.npmjs.org:443", 403, work),
            ("", 405, "/p"), ("not a target \x1b]0;x\x07", 403, "/p"), ("github.com:443", 403, "/p"),
            ("a" * 60 + ".example:443", 403, "/p")]
    with open(log, "w") as fh:
        for target, status, folder in rows:
            fh.write(json.dumps({"time": "t", "folder": folder, "target": target, "status": status, "reason": "r"}) + "\n")
        fh.write("not json\n")
    out = run("net", "log", "--summary").output
    lines = out.splitlines()
    assert "treat it as a request from a stranger" in lines[0]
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
    assert len(commands) == 2 and all(c.startswith("To allow the preset '") for c in commands)
    assert "walls net allow python " in commands[1] or "walls net allow python " in commands[0]
    assert "evil.example" not in " ".join(commands) and "127.0.0.1" not in " ".join(commands)
    assert run("net", "allow", "python").exit_code == 0
    assert "on the list now" in run("net", "log", "--summary").output


# --- walls setup: how much of the network ------------------------------------------

@pytest.fixture
def no_box(monkeypatch):
    """Setup without an image or an installer: only what it writes is looked at."""
    from walls import cli

    return lambda *args, input=None, terminal=False: (
        monkeypatch.setattr(cli, "_at_terminal", lambda: terminal),
        run("setup", "--no-image", "--no-claude", *args, input=input))[1]


def network() -> tuple:
    cfg = C.effective(C.load_raw(), None)
    return cfg["apptainer"]["network"], cfg["network"]["allow"]


def test_a_new_setup_is_limited_without_being_asked(env: dict, no_box) -> None:
    out = no_box("--yes")
    assert out.exit_code == 0, out.output
    mode, allow = network()
    assert mode == "relay" and set(allow) == {e for n in ("claude", "python", "conda") for e in PR.PRESETS[n].entries}
    assert "github.com:443" not in allow and "boxes reach only these" in out.output and "walls net allow" in out.output
    assert "apptainer" in C.load_raw() and "How much" not in out.output
    again = no_box("--yes")                                          # chosen now: not touched, not mentioned
    assert network() == (mode, allow) and "network" not in again.output.lower().replace("no network", "")


def test_a_person_is_asked_once_and_github_by_name(env: dict, no_box) -> None:
    out = no_box(input="\n\n", terminal=True)                        # the default, and no to GitHub
    assert out.exit_code == 0, out.output
    assert "How much of the network may Claude use in a box?" in out.output
    assert "3." not in out.output.split("Choose")[0]                 # no limits is not offered to a new setup
    assert "could be uploaded to any GitHub account" in out.output and "Later: walls net allow github" in out.output
    mode, allow = network()
    assert mode == "relay" and "pypi.org:443" in allow and "github.com:443" not in allow
    assert "How much" not in no_box(terminal=True).output            # not asked again


def test_the_choices(env: dict, no_box) -> None:
    out = no_box(input="1\ny\n", terminal=True)
    mode, allow = network()
    assert mode == "relay" and set(allow) == set(PR.PRESETS["claude"].entries) | set(PR.PRESETS["github"].entries)
    assert "added: github" in out.output
    # the flag says it outright, also later and without a person
    assert no_box("--network", "packages").exit_code == 0 and "pypi.org:443" in network()[1]
    assert no_box("--network", "all").exit_code == 0 and network()[0] == "host"
    assert "no limits" in no_box("--network", "all").output
    assert no_box("--network", "everything").exit_code != 0


def test_an_earlier_setup_is_asked_with_keep_as_the_default_and_not_changed_unasked(env: dict, no_box) -> None:
    assert run("config", "set", "mounts.workdir", "/work", "--global").exit_code == 0      # a file, no network key
    quiet = no_box("--yes")
    assert "was never chosen" in quiet.output and "Left as it is" in quiet.output
    assert "apptainer" not in C.load_raw() and network()[0] == "host"
    kept = no_box(input="\n", terminal=True)
    assert "3. No limits" in kept.output and "This is how it is now" in kept.output
    assert network()[0] == "host" and C.load_raw()["apptainer"]["network"] == "host"      # chosen now, in writing
    assert "How much" not in no_box(terminal=True).output
    # and a start says one line while it is unset
    assert run("config", "unset", "apptainer.network", "--global").exit_code == 0
    assert "was never chosen" in run("--workdir", "/work", "--", "true").output
    assert "was never chosen" not in run("--workdir", "/work", "--dry-run").output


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
    assert out.exit_code == 0 and "srun --pty walls setup" in out.output and not ran and not started
    assert network()[0] == "relay" and "--no-private-pid" not in out.output and "'host'" not in out.output
    monkeypatch.setattr(cli, "private_pid_supported", lambda: True)              # a compute node
    out = run("setup", "--yes")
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

