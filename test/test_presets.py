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
