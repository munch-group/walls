"""``walls setup`` and the shell function ``claude`` in ``~/.bashrc``."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest
from click.testing import CliRunner

from walls import shellalias as A
from walls.cli import walls


#: In a stand-in for a program: 'walls claude prepare' has nothing to ask, or, with STOPPED, was stopped with Ctrl-C.
PREPARED = '[ "$1 $2" = "claude prepare" ] && { [ "$*" = "claude prepare --once" ] && exit ${STOPPED:-0}; exit 9; }\n'


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home of the test's own on a host with Slurm, with bash as the shell."""
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("WALLS_BOX", raising=False)
    monkeypatch.chdir(proj)
    monkeypatch.setattr(A, "available", lambda: True)
    monkeypatch.setattr(A, "own_command", lambda: "")
    return home


def setup(*args: str):
    return CliRunner().invoke(walls, ["setup", "--no-image", "--network", "own", *args], input="")


def test_setup_adds_the_function_without_asking_and_only_once(home: Path) -> None:
    rc = home / ".bashrc"
    rc.write_text("export EDITOR=vi")                                 # no newline at its end
    out = setup()
    assert out.exit_code == 0, out.output
    text = rc.read_text()
    assert text.startswith("export EDITOR=vi\n\n" + A.BEGIN + "\n") and text.endswith(A.END + "\n")
    assert "srun -t 7-00:00:00 " in text and "mem=(--mem-per-cpu 8G)" in text and " -A " not in text
    said = ["Network: Claude reaches only its own service.", "Added the function 'claude' to ~/.bashrc."]
    end = "Open a new terminal, go to your project and type: claude"
    assert [line for line in out.output.splitlines() if "ogin does not" not in line and "image" not in line] == [*said, end]
    again = setup()
    assert rc.read_text() == text and "Added the function" not in again.output and end in again.output   # there already: nothing said
    assert subprocess.run(["bash", "-n", str(rc)]).returncode == 0               # bash takes the file


def test_the_function_knows_where_it_is_run(home: Path, tmp_path: Path) -> None:
    (home / ".bashrc").write_text(A.block("08:00:00", "4g", "proj-1"))
    bin = tmp_path / "bin"
    bin.mkdir()
    for name in ("srun", "walls", "claude"):
        (bin / name).write_text(f'#!/bin/sh\n{PREPARED}echo {name} "$@"\n')
        (bin / name).chmod(0o755)

    def typed(**env: str) -> str:
        return subprocess.run(["bash", "--norc", "-c", f"source {home}/.bashrc; cd /tmp; claude --continue 'a b'"],
                              env={"PATH": f"{bin}:/usr/bin:/bin", "HOME": str(home), **env},
                              capture_output=True, text=True).stdout.strip()

    front = typed()
    assert front.startswith("srun -t 08:00:00 --mem-per-cpu 4g -A proj-1 -J claude-tmp-20")
    assert front.endswith("--pty walls run -- claude --continue a b")
    assert typed(SLURM_JOB_ID="7") == "walls run -- claude --continue a b"            # in a job: a box, no second job
    assert typed(STOPPED="1") == typed(STOPPED="1", SLURM_JOB_ID="7") == ""            # stopped at a question: no box
    assert typed(WALLS_BOX="1", SLURM_JOB_ID="7") == "claude --continue a b"      # in a box: the box's own


@pytest.mark.parametrize("shell", [["bash", "--norc"], ["zsh", "-f"]], ids=["bash", "zsh"])
@pytest.mark.parametrize("typed, srun, claude", [
    ("", "--mem-per-cpu|8G|{J}", ""),
    ("--continue 'a b'", "--mem-per-cpu|8G|{J}", "--continue|a b"),
    ("-c 4 -A 'x y' -- --continue", "--mem-per-cpu|8G|{J}|-c|4|-A|x y", "--continue"),
    ("--mem 32G --", "{J}|--mem|32G", ""),
    ("--mem-per-gpu=9G -- hi", "{J}|--mem-per-gpu=9G", "hi"),
    ("mcp add x -- npx y", "--mem-per-cpu|8G|{J}", "mcp|add|x|--|npx|y"),     # the -- is claude's own
    ("-- -p -- '-text'", "--mem-per-cpu|8G|{J}", "-p|--|-text"),
    ("'fix -- this'", "--mem-per-cpu|8G|{J}", "fix -- this"),
])
def test_options_for_srun_stand_before_two_dashes(home: Path, tmp_path: Path, typed: str, srun: str,
                                                  claude: str, shell: List[str]) -> None:
    if not shutil.which(shell[0]):
        pytest.skip(f"no {shell[0]} here")
    (home / ".bashrc").write_text(A.block())
    bin = tmp_path / "bin"
    bin.mkdir()
    for name in ("srun", "walls", "claude"):
        (bin / name).write_text(f"#!/bin/bash\n{PREPARED}printf %s {name}; printf '|%s' \"$@\"\n")
        (bin / name).chmod(0o755)

    def run(**env: str) -> subprocess.CompletedProcess:
        return subprocess.run([*shell, "-c", f"source {home}/.bashrc; cd /tmp; claude {typed}"],
                              env={"PATH": f"{bin}:/usr/bin:/bin", "HOME": str(home), **env},
                              capture_output=True, text=True)

    said = re.sub(r"-J\|claude-tmp-[0-9:-]+", "{J}", run().stdout)
    tail = f"|{claude}" if claude else ""
    assert said == f"srun|-t|7-00:00:00|{srun}|--pty|walls|run|--|claude{tail}"
    in_job = run(SLURM_JOB_ID="7")
    assert in_job.stdout == f"walls|run|--|claude{tail}"
    assert ("not used" in in_job.stderr) == (typed.startswith("-") and " --" in typed and not typed.startswith("-- "))
    in_box = run(WALLS_BOX="1").stdout.split("|")
    assert in_box[0] == "claude" and ("--" in in_box) == ("-- " in typed + " " and "'fix" not in typed)


@pytest.mark.parametrize("shell", [["bash", "--norc"], ["zsh", "-f"]], ids=["bash", "zsh"])
def test_walls_is_found_when_its_environment_is_not_active(home: Path, tmp_path: Path, monkeypatch, shell: List[str]) -> None:
    if not shutil.which(shell[0]):
        pytest.skip(f"no {shell[0]} here")
    bin, conda, usual = tmp_path / "bin", tmp_path / "my env's" / "bin", tmp_path / "usual"
    for folder, name, says in ((bin, "srun", "srun"), (conda, "walls", "conda"), (usual, "walls", "usual")):
        folder.mkdir(parents=True)
        (folder / name).write_text(f'#!/bin/sh\n{PREPARED}echo {says} "$@"\n')
        (folder / name).chmod(0o755)
    monkeypatch.setattr(A, "own_command", lambda: str(conda / "walls"))
    assert setup().exit_code == 0
    assert "Added" not in setup().output                                          # the same at a second setup

    def typed(path: str, **env: str) -> str:
        return subprocess.run([*shell, "-c", f"source '{home}/.bashrc'; cd /tmp; claude hi"],
                              env={"PATH": f"{path}:/usr/bin:/bin", "HOME": str(home), **env},
                              capture_output=True, text=True).stdout.strip()

    assert typed(f"{bin}").endswith(f"--pty {conda}/walls run -- claude hi")
    assert typed(f"{bin}", SLURM_JOB_ID="7") == "conda run -- claude hi"
    assert typed(f"{bin}:{usual}").endswith("--pty walls run -- claude hi")       # one on PATH comes first
    assert typed(f"{bin}:{usual}", SLURM_JOB_ID="7") == "usual run -- claude hi"


def test_the_command_that_is_running_is_the_one_named(tmp_path: Path, monkeypatch) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "walls").write_text("#!/bin/sh\n")
        (tmp_path / name / "walls").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "b"))
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "a" / "walls"), "setup"])
    assert A.own_command() == str(tmp_path / "a" / "walls")
    monkeypatch.setattr(sys, "argv", ["/x/walls/__main__.py", "setup"])           # python -m walls
    assert A.own_command() == str(tmp_path / "b" / "walls")
    monkeypatch.setenv("PATH", "/nowhere")
    assert A.own_command() == ""


def test_lines_a_person_changed_are_kept_unless_told(home: Path) -> None:
    rc = home / ".bashrc"
    rc.write_text(A.block("12:00:00", "16G", "my-project"))
    out = setup()
    assert "left as it is. 'walls setup --alias' writes it anew." in out.output and "12:00:00" in rc.read_text()
    out = setup("--alias")
    assert out.output.endswith("Open a new terminal for this to take effect.\n") and "go to your project" not in out.output
    assert "7-00:00:00" in rc.read_text() and rc.read_text().count(A.BEGIN) == 1


def test_a_login_that_does_not_read_the_file_is_said(home: Path) -> None:
    said = "Your login does not read ~/.bashrc"
    out = setup()
    assert said in out.output and "line to ~/.bash_profile" in out.output
    (home / ".profile").write_text("# . ~/.bashrc\n")
    out = setup()
    assert said in out.output and "line to ~/.profile" in out.output
    (home / ".profile").write_text("[ -f ~/.bashrc ] && . ~/.bashrc\n")
    assert said not in setup().output
    (home / ".bash_profile").write_text("export A=1\n")                           # bash reads this one and no other
    assert said in setup().output


def test_where_it_is_not_added(home: Path, monkeypatch) -> None:
    rc = home / ".bashrc"
    out = setup("--no-alias")
    assert out.exit_code == 0 and not rc.exists() and "walls run -- claude" in out.output
    monkeypatch.setenv("WALLS_BOX", "1")                                         # in a box
    assert setup().exit_code == 0 and not rc.exists()
    monkeypatch.delenv("WALLS_BOX")
    rc.write_text("alias claude='srun --pty walls run -- claude'\n")                 # an alias of the person's own
    out = setup()
    assert "has an alias 'claude' of your own" in out.output and A.BEGIN not in rc.read_text()
    rc.unlink()
    monkeypatch.setenv("SHELL", "/usr/bin/fish")                                 # another shell
    out = setup()
    assert "claude() {" not in out.output and "for bash and zsh only" in out.output and not rc.exists()
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(A, "available", lambda: False)                           # no Slurm here
    out = setup("--alias")
    assert "there is no srun here" in out.output and not rc.exists()


def test_zsh_gets_the_function_claude_in_its_own_file(home: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SHELL", "/usr/bin/zsh")
    monkeypatch.delenv("ZDOTDIR", raising=False)
    monkeypatch.setattr(A, "guard_available", lambda: True)
    out = setup()
    rc = home / ".zshrc"
    assert out.exit_code == 0 and rc.read_text() == A.block() and not (home / ".bashrc").exists(), out.output
    assert "to ~/.zshrc." in out.output and "Your login does not" not in out.output and "'git'" not in out.output
    monkeypatch.setenv("ZDOTDIR", str(tmp_path))
    setup()
    assert (tmp_path / ".zshrc").read_text() == A.block()


def test_a_login_shell_of_the_site_s_that_starts_bash_is_bash(home: Path, monkeypatch) -> None:
    for shell, name in (("/usr/local/bin/bash-login-check", "bash"), ("/bin/zsh-5.9", "zsh"), ("/bin/tcsh", "tcsh"),
                        ("/usr/bin/nologin", ""), ("", "")):
        monkeypatch.setenv("SHELL", shell)
        assert A.shell() == name
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setattr(A, "running_shell", lambda: "bash")                      # typed in bash all the same
    assert A.shell() == "bash" and A.rcfile() == home / ".bashrc"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_the_shell_walls_was_typed_in(tmp_path: Path) -> None:
    say = tmp_path / "say"
    code = "import sys; sys.path.insert(0, sys.argv[1]); from walls import shellalias as A; print('found', A.running_shell())"
    src = Path(A.__file__).parent.parent
    say.write_text(f'{sys.executable} -c "{code}" {src}\n')
    typed = subprocess.run(["bash", "--norc"], input=say.read_text() + "true\n", capture_output=True, text=True)
    assert typed.stdout == "found bash\n", typed.stderr
    # a script does not count: the shell it was started from does
    if shutil.which("zsh"):
        typed = subprocess.run(["zsh", "-f"], input=f"bash {say}\ntrue\n", capture_output=True, text=True)
        assert typed.stdout == "found zsh\n", typed.stderr


def test_a_bashrc_that_is_a_link_stays_one(home: Path, tmp_path: Path) -> None:
    real = tmp_path / "dotfiles" / "bashrc"
    real.parent.mkdir()
    real.write_text("# mine\n")
    (home / ".bashrc").symlink_to(real)
    assert setup().exit_code == 0
    assert (home / ".bashrc").is_symlink() and A.BEGIN in real.read_text() and real.read_text().startswith("# mine\n\n")


def test_values_for_the_file_are_checked() -> None:
    for time, memory, account in (("1h; rm -rf ~", "8G", ""), ("08:00:00", "8G`id`", ""), ("08:00:00", "8G", "a b"),
                                  ("08:00:00", "8G", "$(id)"), ("", "8G", "")):
        with pytest.raises(A.AliasError):
            A.block(time, memory, account)
    assert "-A my.proj-1" in A.block("1-12:00:00", "500M", "my.proj-1")


def test_a_second_setup_that_fetches_the_image_still_says_how_to_start(home: Path, monkeypatch) -> None:
    from walls import cli

    setup("--no-alias")
    monkeypatch.setattr(cli, "_setup_pull", lambda cfg: None)
    out = CliRunner().invoke(walls, ["setup"], input="")
    assert "Open a new terminal, go to your project and type: claude" in out.output, out.output


def test_check_on_a_front_end_warns_and_says_where_boxes_run(monkeypatch) -> None:
    from walls import provision as P

    monkeypatch.setattr(P, "private_pid_supported", lambda: False)
    monkeypatch.setattr(P.shutil, "which", lambda name: "/usr/bin/srun")
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    ok, said = P._process_check(True)
    assert ok is None and "srun --pty walls check" in said
    monkeypatch.setenv("SLURM_JOB_ID", "7")                                      # a compute node has to allow it
    assert P._process_check(True)[0] is False
    monkeypatch.delenv("SLURM_JOB_ID")
    monkeypatch.setattr(P.shutil, "which", lambda name: None)
    assert P._process_check(True)[0] is False
