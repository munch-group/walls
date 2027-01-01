"""What walls hands to the programs it starts on the host.

walls starts a few programs outside any box: Apptainer, ``bash`` (for the
aliases and the prompt), ``git`` (for ``walls push``), ``unshare`` and an
editor.  A box must have no say in which program that is or in what it is
told through the environment:

* A program is looked up through a ``PATH`` from which every entry in a
  place a box can write has been taken out, and is refused when any step
  of resolving its path lies in such a place.  ``PATH`` often starts with
  an environment inside the walled folder; a ``git`` planted there would
  otherwise be run by ``walls push`` with the user's keys.
* The environment is built from a list of what is allowed, not by taking
  out what is known to be harmful.  ``APPTAINER_BIND`` adds mounts that no
  check of walls knows of; ``GIT_SSH_COMMAND``, ``BASH_ENV`` or
  ``LD_PRELOAD`` name programs to run.  A variable on the list whose value
  is a path into a place a box can write is left out as well.

"A place a box can write" is what `walls.walled` records, and the current
folder.
"""

from __future__ import annotations

import glob
import os
import shlex
import sys
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import walled
from .config import walls_home

#: For every host program.
BASE = ("HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TERM", "COLORTERM", "TZ", "TMPDIR",
        "XDG_CONFIG_HOME")
#: The proxy variables, in both spellings.
PROXY = tuple(v for name in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy")
              for v in (name, name.upper()))
#: Where Apptainer keeps its cache and temporary files (both program names).
APPTAINER = ("APPTAINER_CACHEDIR", "APPTAINER_TMPDIR", "SINGULARITY_CACHEDIR", "SINGULARITY_TMPDIR")
#: Registry logins, for ``walls image pull`` and ``build`` only.
APPTAINER_PULL_PREFIXES = ("APPTAINER_DOCKER_", "SINGULARITY_DOCKER_")

#: What each kind of program gets on top of `BASE`.
KINDS: Dict[str, Tuple[str, ...]] = {
    # bash -ic, unshare, apptainer --version
    "plain": (),
    # The Apptainer that starts a box.  Apptainer lets the proxy variables
    # through into the box, and compute nodes may reach the internet only
    # through the proxy; one that holds a login is left out (`holds_login`).
    "box": APPTAINER + PROXY,
    # walls image pull and build
    "image": APPTAINER + PROXY,
    # git: credential helpers, ssh and signing need these
    "git": ("SSH_AUTH_SOCK", "GIT_SSL_CAINFO", "GIT_ASKPASS", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE",
            "GPG_TTY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") + PROXY,
    "editor": ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR"),
}

#: For every git that walls runs on the host.  Git appends to the files that
#: ``trace2.*`` names in the user's git settings, whatever the command; where a
#: box can write a file these settings include, it could name any file of the user.
GIT_NO_TRACE = {"GIT_TRACE2": "0", "GIT_TRACE2_EVENT": "0", "GIT_TRACE2_PERF": "0"}


def holds_login(name: str, value: str) -> bool:
    """Whether the proxy variable *name* has a value with a user name or password in it.

    ``http://user:password@proxy:3128`` gives whoever reads the variable the
    login for the proxy, and a box reads its environment.  Any ``@`` counts:
    a password may itself hold a ``/`` or be percent-encoded, a value may
    lack ``scheme://``, and a token can stand alone before the ``@``.
    ``no_proxy`` is a list of hosts and is never a login.
    """
    return name in PROXY and name.lower() != "no_proxy" and "@" in value


#: Used when no entry of ``PATH`` is left.
DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"


class HostProgramError(Exception):
    """A host program cannot be used: not found, or in a place a box can write."""


def current_folder() -> List[str]:
    """The folder walls runs in, as a place a box may be given; empty when there is none or it is ``/``.

    walls refuses to wall ``/``, and the job of ``walls fetch --complete``
    runs there: counted, it would put every program of the host in doubt.
    """
    try:
        here = os.path.realpath(os.getcwd())
    except OSError:
        return []
    return [] if here == "/" else [here]


def checker(also: Sequence[os.PathLike | str] = (), cwd: bool = True) -> Callable[[str], Optional[str]]:
    """A function that says in which place a box can write a path lies, if any.

    The places are the record, the box homes, the default scratch root, the
    current folder and *also*.  No configuration is read: a job starts walls on a compute
    node with nothing but the record, and every launch writes the box home
    and the scratch root it uses to the record.

    Parameters
    ----------
    also
        Further places a box can write.
    cwd
        False to leave the current folder out: for a question about a file
        the user names, where only what boxes have in fact been given counts.
    """
    recorded = walled.entries()
    known = [e.path for e in recorded]
    # the box homes and the default scratch root: in the record only after the first launch
    # ("home": the one home all boxes shared before 0.6.0)
    known += [os.path.realpath(walls_home() / name) for name in ("homes", "home", "work")]
    if cwd:
        known += current_folder()
    known += [os.path.realpath(str(p)) for p in also]
    known = list(dict.fromkeys(known))
    roots = list(dict.fromkeys([os.path.realpath(walls_home() / "work"),
                                *(e.path for e in recorded if e.kind == "work")]))
    seen: Dict[str, Optional[str]] = {}

    def place(path: str) -> Optional[str]:
        if path not in seen:
            found = None
            for form in walled.steps(path):
                found = next((p for p in known if walled.is_within(form, p)), None) or walled.learn(form, roots)
                if found:
                    break
            seen[path] = found
        return seen[path]

    return place


def safe_path(path_value: str, place: Callable[[str], Optional[str]]) -> Tuple[str, List[str]]:
    """Take the entries a box can write out of a ``PATH`` value.

    Returns
    -------
    :
        ``(the PATH to use, the entries left out)``.  Relative and empty
        entries (the current folder) are left out too.
    """
    kept: List[str] = []
    dropped: List[str] = []
    for entry in path_value.split(os.pathsep):
        if not entry or not os.path.isabs(entry) or place(entry):
            if entry:
                dropped.append(entry)
            continue
        if entry not in kept:
            kept.append(entry)
    return (os.pathsep.join(kept) or DEFAULT_PATH), dropped


def build(kind: str = "plain", also: Sequence[os.PathLike | str] = (),
          environ: Optional[Dict[str, str]] = None, extra: Optional[Dict[str, str]] = None,
          left_out: Optional[List[str]] = None) -> Dict[str, str]:
    """Build the environment for a host program of *kind* (see `KINDS`).

    Parameters
    ----------
    also
        Places a box can write that are not in the record yet.
    environ
        The environment to take values from (default: that of walls).
    extra
        Variables walls sets itself; added as they are.
    left_out
        If given, a line is appended for every variable that was on the
        list but pointed into a place a box can write, and for every
        ``PATH`` entry taken out.

    Returns
    -------
    :
        The environment.  ``PATH`` is always set.
    """
    environ = dict(os.environ if environ is None else environ)
    place = checker(also)
    notes: List[str] = []
    allowed = set(BASE) | set(KINDS[kind])
    prefixes: Tuple[str, ...] = ("LC_",) + (APPTAINER_PULL_PREFIXES if kind == "image" else ())
    env: Dict[str, str] = {}
    for name, value in environ.items():
        if name not in allowed and not name.startswith(prefixes):
            continue
        if kind == "box" and holds_login(name, value):
            notes.append(f"{name} is not handed to the box: its value holds a login for the proxy "
                         "(text before an '@'), which the box could read")
            continue
        where = place(value) if value.startswith("/") else None
        if where:
            notes.append(f"{name} is not handed on: it points into {where}, which a box can write")
            continue
        env[name] = value
    env["PATH"], dropped = safe_path(environ.get("PATH", ""), place)
    notes += [f"PATH entry {walled.printable(d)} is not used for host programs: a box can write there"
              for d in dropped if os.path.isabs(d)]
    env.setdefault("HOME", os.path.expanduser("~"))
    env.update(extra or {})
    if left_out is not None:
        left_out.extend(notes)
    return env


def ignored(environ: Optional[Dict[str, str]] = None) -> List[str]:
    """The Apptainer variables in the environment that walls does not hand on.

    For ``walls check``: someone who set ``APPTAINER_BIND`` or
    ``APPTAINERENV_X`` should hear that it has no effect on a box.
    """
    environ = dict(os.environ if environ is None else environ)
    kept = set(APPTAINER)
    return sorted(n for n in environ
                  if n.startswith(("APPTAINER", "SINGULARITY")) and n not in kept
                  and not n.startswith(APPTAINER_PULL_PREFIXES)
                  and n not in ("APPTAINER_NAME", "APPTAINER_CONTAINER", "SINGULARITY_NAME", "SINGULARITY_CONTAINER"))


#: Programs the conda package of walls brings along: ``walls push`` needs a recent git, and gh has the GitHub login.
BROUGHT = ("git", "gh")


def own_program(name: str) -> Optional[str]:
    """The program *name* of walls' own environment, when walls is a conda package there; else None.

    The package depends on the programs of `BROUGHT`, and ``pixi global
    install walls`` puts none but ``walls`` on ``PATH``.  For a walls from
    pip, ``sys.prefix`` may be the system's ``/usr`` or an environment with
    an old git: what is on ``PATH`` counts there.
    """
    if name not in BROUGHT or not glob.glob(os.path.join(glob.escape(sys.prefix), "conda-meta", "walls-[0-9]*.json")):
        return None
    path = os.path.join(sys.prefix, "bin", name)
    return path if os.path.isfile(path) and os.access(path, os.X_OK) else None


def find(name: str, also: Sequence[os.PathLike | str] = (), environ: Optional[Dict[str, str]] = None) -> str:
    """Return the absolute path of the host program *name*.

    A name without a slash is looked up through the ``PATH`` that `build`
    makes, after walls' own environment (`own_program`); a candidate that is reached through a place a box can write (a
    link in a folder on ``PATH``) is passed over.  A name with a slash is
    taken as it is and refused if it lies in such a place.

    Raises
    ------
    HostProgramError
        If there is no such program outside what boxes can write.
    """
    environ = dict(os.environ if environ is None else environ)
    place = checker(also)
    if "/" in name:
        path = os.path.abspath(os.path.expanduser(name))
        where = place(path)
        if where:
            raise HostProgramError(f"{walled.printable(name)} is in {where}, a folder a box can write to; "
                                   "walls does not run a program from there")
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            raise HostProgramError(f"{walled.printable(name)} is not a program")
        return path
    own = own_program(name)
    if own and not place(own):
        return own
    usable, _ = safe_path(environ.get("PATH", ""), place)
    passed: List[str] = []
    for folder in usable.split(os.pathsep):
        candidate = os.path.join(folder, name)
        if not (os.path.isfile(candidate) and os.access(candidate, os.X_OK)):
            continue
        if place(candidate):
            passed.append(candidate)
            continue
        return candidate
    if passed:
        raise HostProgramError(f"the only '{name}' on PATH ({walled.printable(passed[0])}) is reached through "
                               "a folder a box can write to; walls does not run it")
    raise HostProgramError(f"'{name}' was not found on PATH (entries in folders a box can write are not used)")


def editor_command(environ: Optional[Dict[str, str]] = None,
                   also: Sequence[os.PathLike | str] = ()) -> List[str]:
    """The editor to start, as an argument list with an absolute program.

    ``VISUAL``, else ``EDITOR``, names the editor (its first word is looked
    up as any program, see `find`).  If the one named cannot be used,
    nothing else is started in its place.  With neither set,
    ``sensible-editor``, ``vim``, ``nano`` and ``vi`` are tried.

    Raises
    ------
    HostProgramError
        If the editor named cannot be used, or none is found.
    """
    environ = dict(os.environ if environ is None else environ)
    for variable in ("VISUAL", "EDITOR"):
        try:
            words = shlex.split(environ.get(variable, ""))
        except ValueError:
            words = []
        if words:
            try:
                return [find(words[0], also, environ), *words[1:]]
            except HostProgramError as exc:
                raise HostProgramError(f"{variable} is {walled.printable(environ[variable])}: {exc}") from exc
    for name in ("sensible-editor", "vim", "nano", "vi"):
        try:
            return [find(name, also, environ)]
        except HostProgramError:
            continue
    raise HostProgramError("no editor found; set EDITOR")
