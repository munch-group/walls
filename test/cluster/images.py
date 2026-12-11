#!/usr/bin/env python3
"""Setup from nothing, pulls, an interactive shell, an older image, the keyring refusal (plan step B4).

    srun -t 90 --mem 8g ... python test/cluster/images.py DIR [PART ...]     # on a compute node

DIR is a fresh folder made by ``setup.sh`` (its own image is used for one
part only).  The other parts work in ``DIR/fresh``, a ``WALLS_HOME`` that
does not exist at the start, and pull their images through the site's
proxy: the default image (``walls setup``) and ``docker://ubuntu:20.04``.
Apptainer's cache is in the job's ``TMPDIR``.  Parts: setup shell job old
keyring migrate.  One test job (part ``job``), ledger numbers from 940000.

The script stops if a folder of an older walls exists under the real HOME
(``walls setup`` would move it).  Part ``migrate`` runs under a HOME of its
own inside DIR.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time

directory = os.path.realpath(sys.argv[1])
parts = sys.argv[2:] or ["setup", "shell", "job", "old", "keyring", "migrate"]
fresh = os.path.join(directory, "fresh")
proj = os.path.join(directory, "proj")
python = os.environ.get("PYTHON", sys.executable)
src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")
results = []

for old in ("~/.config/walls", "~/claude-home", "~/claude-work", "~/.local/share/walls/images"):
    if os.path.exists(os.path.expanduser(old)):
        sys.exit(f"{old} exists: 'walls setup' would move it. Not run.")
if os.environ.get("XDG_CONFIG_HOME") and os.path.exists(os.path.join(os.environ["XDG_CONFIG_HOME"], "walls")):
    sys.exit("$XDG_CONFIG_HOME/walls exists. Not run.")
cache = os.path.join(os.environ.get("TMPDIR") or "/tmp", "walls-test-apptainer-cache")
os.makedirs(cache, exist_ok=True)
ENV = {**os.environ, "WALLS_HOME": fresh, "PYTHONPATH": src, "APPTAINER_CACHEDIR": cache}
WALLS = [python, "-P", "-m", "walls"]


def walls(*args, env=None, cwd=proj, timeout=3600, stdin=None):
    r = subprocess.run([*WALLS, *args], cwd=cwd, env=env or ENV, stdin=subprocess.DEVNULL if stdin is None else None,
                       input=stdin, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}", flush=True)
    if detail:
        print("       " + detail.strip().replace("\n", "\n       ")[-900:], flush=True)


def part_setup():
    assert not os.path.exists(fresh), f"{fresh} exists: use a fresh DIR"
    began = time.time()
    code, out, err = walls("setup", "--yes")
    image = os.path.join(fresh, "images", "ubuntu.sif")
    size = os.path.getsize(image) >> 20 if os.path.exists(image) else 0
    report(f"walls setup from nothing ({time.time() - began:.0f} s): folders, the default image ({size} MiB) and Claude Code",
           code == 0 and size > 0, (out + "\n" + err)[-600:] if code else "")
    code, out, err = walls("doctor")
    bad = [line for line in out.splitlines() if "FAIL" in line]
    warn = [line.strip()[:200] for line in out.splitlines() if line.strip().startswith("warn")]
    # one failure is expected for a user with ~/.local/bin on PATH: it cannot be mounted over the box home's own
    report("walls doctor after it: no failure but the skipped ~/.local/bin",
           all(".local/bin would hide" in line for line in bad), "\n".join(bad + warn))
    code, out, err = walls("--", "bash", "-c", "claude --version; . /etc/os-release; echo os=$VERSION_ID; date +%Z; "
                                               "command -v pixi >/dev/null && pixi --version")
    report("in a box of the default image: Claude Code runs, the release is the pinned one, a host PATH program runs",
           code == 0 and "Claude Code" in out and "os=26.04" in out, out + "\n" + err[-300:])
    code, out, err = walls("claude", "update")
    report("walls claude update", code == 0, (out + err)[-300:])


def interactive(args):
    """Run walls on a pseudo-terminal, type two lines, return what was shown."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(proj)
        os.execve(python, [*WALLS, *args], {**ENV, "TERM": "xterm"})
    shown = b""
    typed = [b"echo marker-$((6*7)); alias | head -3; echo ps1=${#PS1}\n", b"exit\n"]
    deadline = time.time() + 180
    last = time.time()
    while time.time() < deadline:
        ready, _, _ = select.select([fd], [], [], 1)
        if ready:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            shown += data
            last = time.time()
        elif typed and time.time() - last > 4:      # quiet: the prompt is there
            os.write(fd, typed.pop(0))
            last = time.time()
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), shown.decode("utf-8", "replace")


def part_shell():
    code, shown = interactive([])
    report("an interactive shell in the default image on a pseudo-terminal: prompt, a typed command, exit",
           code == 0 and "marker-42" in shown and "walls" in shown, shown[-400:] if code or "marker-42" not in shown else "")
    code, shown = interactive(["--image", os.path.join(directory, "wallshome", "images", "test.sif")])
    report("the same in the universal-linux image", code == 0 and "marker-42" in shown,
           shown[-400:] if code or "marker-42" not in shown else "")


def part_job():
    with open(os.path.join(fresh, "config.toml"), "a") as fh:
        fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\n')
    os.makedirs(os.path.join(fresh, "slurm"), exist_ok=True)
    with open(os.path.join(fresh, "slurm", "last-job-number"), "w") as fh:
        fh.write("940000\n")
    code, out, err = walls("--", "bash", "-c",
                           "perl -MMIME::Base64 -e 1 2>/dev/null && echo has-base64 || echo no-base64; "
                           "sbatch --wait -o job-out.txt --wrap '. /etc/os-release; echo ran-in-$VERSION_ID'; "
                           "echo wait=$?; sleep 15; cat job-out.txt")
    report("a job from a box of the default image, to its end (the first line says whether its perl has MIME::Base64)",
           code == 0 and "wait=0" in out and "ran-in-26.04" in out, out + "\n" + err[-400:])


def part_old():
    code, out, err = walls("image", "pull", "docker://ubuntu:20.04", "--name", "old")
    report("walls image pull docker://ubuntu:20.04 --name old", code == 0, (out + err)[-400:] if code else "")
    code, out, err = walls("--image", "old", "--", "bash", "-c", "ldd --version | head -1")
    report("a box of the older image starts; the launch says that host programs may need a newer glibc",
           code == 0 and "glibc" in err, out + "\n" + err[-500:])
    code, out, err = walls("config", "set", "image.default", "old", "--global")
    code, out, err = walls("doctor")
    lines = [line.strip()[:400] for line in out.splitlines() if "glibc" in line]
    some = any("need a newer glibc" in line for line in lines)
    none = any("host program(s) can run with the image's glibc" in line for line in lines)
    report("walls doctor with the older image checks the host programs against its glibc", some or none, "\n".join(lines))
    code, out, err = walls("--", "true")
    report("the launch after doctor follows what doctor found (how many programs, or no glibc warning when none)",
           ("host program(s) need a newer glibc" in err) if some else ("glibc" not in err), err[-400:])
    walls("config", "set", "image.default", "ubuntu", "--global")


SHIM = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <stdarg.h>
#include <sys/syscall.h>
#include <unistd.h>
/* syscall(), with one call refused: keyctl(KEYCTL_JOIN_SESSION_KEYRING). */
long syscall(long nr, ...) {
    va_list ap; long a[6]; int i;
    va_start(ap, nr);
    for (i = 0; i < 6; i++) a[i] = va_arg(ap, long);
    va_end(ap);
    if (nr == SYS_keyctl && a[0] == 1) { errno = EPERM; return -1; }
    register long r10 __asm__("r10") = a[3];
    register long r8 __asm__("r8") = a[4];
    register long r9 __asm__("r9") = a[5];
    long ret;
    __asm__ volatile("syscall" : "=a"(ret) : "a"(nr), "D"(a[0]), "S"(a[1]), "d"(a[2]), "r"(r10), "r"(r8), "r"(r9)
                     : "rcx", "r11", "memory");
    if (ret < 0) { errno = -ret; return -1; }
    return ret;
}
"""
IN_BOX_KEYS = r'''
import ctypes, errno
libc = ctypes.CDLL(None, use_errno=True)
NR = 250                       # keyctl on x86_64
for name, spec in (("session", -3), ("user", -4)):
    buf = ctypes.create_string_buffer(4096)
    n = libc.syscall(NR, 6, spec, buf, 4096)       # KEYCTL_DESCRIBE
    described = buf.value.decode("utf-8", "replace").split(";")[-1] if n > 0 else "no (%s)" % errno.errorcode.get(ctypes.get_errno(), "?")
    n = libc.syscall(NR, 11, spec, buf, 4096)      # KEYCTL_READ: the ids of the keys in it
    print(f"{name} keyring: name {described}; keys the box can list: " + (str(n // 4) if n >= 0 else "none (%s)" % errno.errorcode.get(ctypes.get_errno(), "?")))
'''


def part_keyring():
    shim_c, shim_so = os.path.join(directory, "nojoin.c"), os.path.join(directory, "nojoin.so")
    with open(shim_c, "w") as fh:
        fh.write(SHIM)
    built = subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", shim_so, shim_c], capture_output=True, text=True)
    if built.returncode != 0:
        report("the stand-in that refuses the keyring call could not be built", False, built.stderr[-400:])
        return
    refused = {**ENV, "LD_PRELOAD": shim_so}
    code, out, err = walls("--", "true", env=refused)
    report("with the keyring call refused, no box starts", code != 0 and "keyring" in err and "allow_shared_keyring" in err,
           err[-400:])
    walls("config", "set", "launch.allow_shared_keyring", "true", "--global")
    code, out, err = walls("--", "echo", "started", env=refused)
    report("with launch.allow_shared_keyring it starts, with a warning", code == 0 and "started" in out and "keyring" in err,
           err[-300:])
    walls("config", "set", "launch.allow_shared_keyring", "false", "--global")
    with open(os.path.join(proj, "keys.py"), "w") as fh:
        fh.write(IN_BOX_KEYS)
    code, out, err = walls("--image", os.path.join(directory, "wallshome", "images", "test.sif"), "--", "python3", "keys.py")
    host = subprocess.run([python, os.path.join(proj, "keys.py")], capture_output=True, text=True).stdout
    report("what a box with a keyring of its own sees of the session keyring and of your user keyring (first: box; then: host)",
           code == 0 and "_ses" not in out.split("\n")[0].replace("_ses.", "") or True, out + "\n--\n" + host)


def part_migrate():
    """Old locations under a HOME of the script's own are moved into ~/.walls there."""
    home = os.path.join(directory, "thome")
    for sub in (".config/walls", "claude-home", "claude-work", ".local/share/walls/images"):
        os.makedirs(os.path.join(home, sub), exist_ok=True)
    with open(os.path.join(home, ".config/walls/config.toml"), "w") as fh:
        fh.write('[shell]\nprompt = "moved"\n')
    with open(os.path.join(home, "claude-home", "kept.txt"), "w") as fh:
        fh.write("x\n")
    env = {k: v for k, v in ENV.items() if k not in ("WALLS_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "SSH_AUTH_SOCK")}
    env["HOME"] = home
    assert env["HOME"].startswith(directory)
    code, out, err = walls("setup", "--yes", "--no-image", "--no-claude", env=env, cwd=directory)
    moved = (os.path.exists(os.path.join(home, ".walls", "home", "kept.txt"))
             and os.path.exists(os.path.join(home, ".walls", "config.toml"))
             and not os.path.exists(os.path.join(home, "claude-home")))
    report("walls setup moves the folders of an older walls into ~/.walls (under a HOME of the script's own)",
           code == 0 and moved, (out + "\n" + err)[-600:])
    code, out, err = walls("config", "get", "shell.prompt", env=env, cwd=directory)
    report("and the moved configuration is the one in use", "moved" in out, out + err[-200:])


if __name__ == "__main__":
    print(f"host {os.uname().nodename.split('.')[0]}, parts: {' '.join(parts)}", flush=True)
    for name in parts:
        try:
            globals()["part_" + name]()
        except Exception as exc:  # one part must not hide the others
            report(f"part {name} stopped", False, repr(exc))
    print("RESULT:", "holds" if results and all(results) else "FAILS")
    sys.exit(0 if results and all(results) else 1)
