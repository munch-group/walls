"""Host shell environment: bash aliases, host PATH mounts and the box rcfile."""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import subprocess
from typing import Iterable, List, Sequence, Tuple

#: One line of ``alias -p`` output: ``alias name='value'``.
_ALIAS_RE = re.compile(r"^alias (?:-- )?([A-Za-z0-9_.:+@%,-]+)='(?:[^']|'\\'')*'$")


def capture_aliases(timeout: float = 10.0) -> List[str]:
    """Return the ``alias`` definitions of the user's interactive bash.

    Runs ``bash -ic 'alias -p'`` on the host (so ``~/.bashrc`` is read) and
    keeps only well-formed ``alias name='value'`` lines.  Returns an empty
    list if bash fails or times out.
    """
    try:
        res = subprocess.run(
            ["bash", "-ic", "alias -p"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_aliases(res.stdout)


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
        The walled folder (real path).  Entries inside it are skipped: the
        folder is already available read-write at ``/work``.
    never_prefix
        Directories that must never be mounted as a whole (e.g. ``/`` and the
        home directories).  An entry whose parent is one of these, an
        ancestor of one, or a top-level directory such as ``/opt``, is
        mounted as the directory itself.

    Returns
    -------
    :
        ``(mounts, entries)``: the deduplicated directories to bind read-only
        and the host ``PATH`` entries (real paths, in order) to append to the
        container ``PATH``.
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
        if _excluded(real, exclude) or _is_within(real, cwd):
            continue
        entries.append(real)
        mount = real
        if os.path.basename(real) == "bin":
            parent = os.path.dirname(real)
            too_broad = parent.count("/") < 2 or any(_is_within(g, parent) for g in guard)
            if not too_broad and not _excluded(parent, exclude) and not _is_within(cwd, parent):
                mount = parent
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
) -> str:
    """Return the bash rcfile used inside a box.

    It sources the box home's own ``~/.bashrc`` first (shared by all boxes),
    then sets the prompt, appends host ``PATH`` entries after the container's
    own and defines imported aliases.
    """
    lines = [
        "# Generated by walls at every launch; edits here are not kept.",
        "[ -f ~/.bashrc ] && . ~/.bashrc",
        "unset PROMPT_COMMAND",
        f"export BOX={shlex.quote(box)}",
        f"PS1={shlex.quote(prompt)}",
    ]
    if path_append:
        joined = ":".join(path_append)
        lines.append(f"export PATH=\"$PATH\":{shlex.quote(joined)}")
    if aliases:
        lines.append("# Aliases imported from the host")
        lines.extend(aliases)
    return "\n".join(lines) + "\n"

