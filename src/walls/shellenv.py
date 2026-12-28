"""Host shell environment: bash aliases, host PATH mounts and the box rcfile."""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import subprocess
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

#: One line of ``alias -p`` output: ``alias name='value'``.
_ALIAS_RE = re.compile(r"^alias (?:-- )?([A-Za-z0-9_.:+@%,-]+)='(?:[^']|'\\'')*'$")


#: Separates the aliases from the prompt in the output of `capture_host_shell`.
_PS1_MARK = "__walls_host_PS1__"

#: The prompt used when the host's cannot be read or cannot be used in a box.
FALLBACK_PROMPT = r"\w\$ "


def capture_host_shell(timeout: float = 10.0, also: Sequence[os.PathLike | str] = (),
                       environ: Optional[Dict[str, str]] = None) -> Tuple[List[str], Optional[str]]:
    """Return the aliases and the prompt of the user's interactive bash.

    Runs one ``bash -i`` on the host (so ``~/.bashrc`` is read).  Of the
    aliases only well-formed ``alias name='value'`` lines are kept.  The
    prompt is the value of ``PS1``, or None if it is empty.  Returns
    ``([], None)`` if bash fails or times out.

    ``~/.bashrc`` runs programs by name.  So bash is started with the
    environment and ``PATH`` of `walls.hostenv` (nothing in a place a box
    can write), in ``/`` and not in the walled folder.  A prompt or alias
    that depends on a variable or ``PATH`` entry left out there comes out
    differently than in the user's own shell.

    Parameters
    ----------
    also
        Places a box can write that are not in the record yet.
    environ
        The environment to build from (default: that of walls).
    """
    from . import hostenv  # imported here: hostenv is not needed to render an rcfile

    try:
        bash = hostenv.find("bash", also, environ)
    except hostenv.HostProgramError:
        return [], None
    try:
        res = subprocess.run(
            [bash, "-ic", f"alias -p; printf '\\n%s\\n%s' {_PS1_MARK} \"$PS1\""],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            text=True,
            env=hostenv.build("plain", also, environ),
            cwd="/",
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return [], None
    head, mark, ps1 = res.stdout.rpartition(f"\n{_PS1_MARK}\n")
    if not mark:
        return parse_aliases(res.stdout), None
    return parse_aliases(head), ps1 or None


def capture_aliases(timeout: float = 10.0) -> List[str]:
    """Return the ``alias`` definitions of the user's interactive bash."""
    return capture_host_shell(timeout)[0]


def box_prompt(prompt: str, prefix: str, host_prompt: Optional[str]) -> str:
    """Return the ``PS1`` of a box.

    Parameters
    ----------
    prompt
        The ``shell.prompt`` setting: ``host`` to use the host's prompt, or
        a ``PS1`` string.
    prefix
        The ``shell.prompt_prefix`` setting, put in front of the prompt.
    host_prompt
        The host's ``PS1``, if known.

    Returns
    -------
    :
        *prefix* followed by the prompt.  A host prompt that runs commands
        (``$(...)`` or backticks) is replaced by `FALLBACK_PROMPT`, since
        the functions and programs it calls are usually missing in a box and
        would fail at every prompt.
    """
    if prompt == "host":
        prompt = host_prompt or FALLBACK_PROMPT
        if "$(" in prompt or "`" in prompt:
            prompt = FALLBACK_PROMPT
    return prefix + prompt


def parse_aliases(text: str) -> List[str]:
    """Keep the well-formed single-line ``alias`` definitions from *text*."""
    return [ln for ln in text.splitlines() if _ALIAS_RE.match(ln.strip())]


#: A colour option such as ``--color`` or ``--color=auto``.
_COLOR_OPT_RE = re.compile(r"^--colou?r(=[A-Za-z]+)?$")
#: An option word without anything the shell would interpret.
_PLAIN_OPT_RE = re.compile(r"^-[A-Za-z0-9=_.,:+@%-]*$")
#: A bare command name (no path).
_COMMAND_RE = re.compile(r"^[A-Za-z0-9_.+-]+$")


def color_aliases(aliases: Sequence[str]) -> List[str]:
    """Keep the aliases that only run a command with a colour option.

    An alias is kept if its value is a bare command name followed by option
    words only, one of which is ``--color`` (with or without a value), e.g.
    ``alias ls='ls --color=auto'`` or ``alias ll='ls -l --color=auto'``.
    Such an alias refers to no host path and runs nothing but the named
    command, so it works the same way inside a box.

    Parameters
    ----------
    aliases
        ``alias name='value'`` lines as returned by :func:`parse_aliases`.

    Returns
    -------
    :
        The colour aliases, in their original order.
    """
    kept: List[str] = []
    for line in aliases:
        try:
            definition = shlex.split(line.strip())[-1]
            words = shlex.split(definition.partition("=")[2])
        except (ValueError, IndexError):
            continue
        if len(words) < 2 or not _COMMAND_RE.match(words[0]):
            continue
        opts = words[1:]
        if all(_PLAIN_OPT_RE.match(w) for w in opts) and any(_COLOR_OPT_RE.match(w) for w in opts):
            kept.append(line)
    return kept


def _is_within(path: str, parent: str) -> bool:
    """True if *path* equals *parent* or lies below it (both absolute, normalised)."""
    parent = parent.rstrip("/") or "/"
    return path == parent or path.startswith(parent if parent == "/" else parent + "/")


def _excluded(path: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(path, pat) or path == pat for pat in patterns)


def host_path_mounts(
    path_env: str,
    exclude: Sequence[str],
    cwd: str,
    never_prefix: Iterable[str] = (),
    parents: Optional[Sequence[str]] = None,
    left_out: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[List[str], List[str]]:
    """Work out what to mount read-only so host ``PATH`` entries work in a box.

    Parameters
    ----------
    path_env
        The host ``PATH`` value.
    exclude
        Glob patterns; entries whose real path matches are skipped (system
        directories that the container provides itself).
    cwd
        The walled folder (real path).  Entries inside it are kept but need
        no mount: the folder is already mounted read-write itself.
    never_prefix
        Directories that must never be mounted as a whole (e.g. ``/`` and the
        home directories).  An entry whose parent is one of these, an
        ancestor of one, or a top-level directory such as ``/opt``, is
        mounted as the directory itself.
    parents
        Folders (real paths) whose inside may be mounted whole.  An entry
        ``.../bin`` gets the folder it lies in mounted only when that folder
        is one of these or lies inside one; every other entry is mounted by
        itself.  ``None`` means any folder (how it was before walls 0.4).
    left_out
        If given, ``(entry, parent)`` is added for each entry that was
        mounted by itself only because its parent is not among *parents*.

    Returns
    -------
    :
        ``(mounts, entries)``: the deduplicated directories to bind read-only
        and the host ``PATH`` entries (real paths, in order) to append to the
        container ``PATH``.  The entries include those inside *cwd*; the
        caller maps them to where the walled folder is mounted in the box.
    """
    guard = [os.path.realpath(p) for p in never_prefix] + ["/"]
    entries: List[str] = []
    mounts: List[str] = []
    for raw in path_env.split(os.pathsep):
        if not raw or not os.path.isabs(raw):
            continue
        real = os.path.realpath(raw)
        if not os.path.isdir(real) or real in entries:
            continue
        if _excluded(real, exclude):
            continue
        entries.append(real)
        if _is_within(real, cwd):
            continue
        mount = real
        if os.path.basename(real) == "bin":
            parent = os.path.dirname(real)
            too_broad = parent.count("/") < 2 or any(_is_within(g, parent) for g in guard)
            if not too_broad and not _excluded(parent, exclude) and not _is_within(cwd, parent):
                if parents is None or any(_is_within(parent, named) for named in parents):
                    mount = parent
                elif left_out is not None:
                    left_out.append((real, parent))
        mounts.append(mount)
    return dedup_nested(mounts), entries


def dedup_nested(paths: Sequence[str]) -> List[str]:
    """Drop duplicates and any path that lies inside another path in the list."""
    uniq = sorted(set(paths), key=lambda p: (p.count("/"), p))
    kept: List[str] = []
    for p in uniq:
        if not any(_is_within(p, k) for k in kept):
            kept.append(p)
    # keep the original order of first appearance for readability
    order = {p: i for i, p in reversed(list(enumerate(paths)))}
    return sorted(kept, key=lambda p: order[p])


def render_rcfile(
    box: str,
    prompt: str,
    path_append: Sequence[str] = (),
    aliases: Sequence[str] = (),
    path_prepend: Sequence[str] = (),
) -> str:
    """Return the bash rcfile used inside a box.

    It sources the box home's own ``~/.bashrc`` first (shared by the boxes of the folder),
    then sets the prompt, appends host ``PATH`` entries after the container's
    own and defines imported aliases.  Entries in *path_prepend* (the Slurm
    commands of a box with Slurm access) go before everything else.
    """
    lines = [
        "# Generated by walls at every launch; edits here are not kept.",
        "[ -f ~/.bashrc ] && . ~/.bashrc",
        "unset PROMPT_COMMAND",
        f"export BOX={shlex.quote(box)}",
        f"PS1={shlex.quote(prompt)}",
    ]
    if path_prepend:
        lines.append(f"export PATH={shlex.quote(':'.join(path_prepend))}:\"$PATH\"")
    if path_append:
        joined = ":".join(path_append)
        lines.append(f"export PATH=\"$PATH\":{shlex.quote(joined)}")
    if aliases:
        lines.append("# Aliases imported from the host")
        lines.extend(aliases)
    return "\n".join(lines) + "\n"

