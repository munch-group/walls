"""Looking at an Apptainer definition file before ``walls image build`` runs it.

Building a definition file is running a program on the host, as the user:

* ``%setup`` and ``%pre`` run outside any container.
* ``%post`` runs in the new image's root, but with the host's ``/tmp``,
  processes and network.
* ``%files`` copies host files into the image, where the next box reads
  them.  So does the header: ``Bootstrap: localimage`` with ``From: ~/.ssh``.

A definition file that lies where a box can write was written, or could
have been changed, by a box.  It is refused, unless the user says to build
it all the same; then the parts that reach the host directly are refused
anyway, and the file is shown and a question asked.  For the user's own
definition file elsewhere, the host files it copies must not lie where a
box can write (a box that replaces ``environment.yml`` by a link to a key
file gets the key copied into the image).
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

#: Bootstrap agents that fetch from a registry and read nothing on the host.
REGISTRY_BOOTSTRAPS = ("docker", "oras", "library")
#: Sections that run on, or copy from, the host directly.
HOST_SECTIONS = ("setup", "pre", "files", "appfiles")
#: Largest definition file walls reads.
MAX_BYTES = 1_000_000


class DefinitionError(Exception):
    """The definition file is not built; the message says why."""


@dataclass
class Stage:
    """One stage of a definition: its header and its sections."""

    #: ``(key in lower case, value, line number)`` for every header line.
    header: List[Tuple[str, str, int]] = field(default_factory=list)
    #: ``(name in lower case, arguments, lines, line number)`` for every section.
    sections: List[Tuple[str, str, List[str], int]] = field(default_factory=list)

    def get(self, key: str) -> Optional[str]:
        """The value Apptainer uses for *key*: the last one given."""
        found = [v for k, v, _ in self.header if k == key]
        return found[-1] if found else None


def parse(text: str) -> List[Stage]:
    """Split a definition into its stages.

    A header line is ``Key: value``.  A section starts with ``%name`` at the
    beginning of a line.  A ``Bootstrap:`` line after a section starts a new
    stage.  Keys and section names are lower-cased: Apptainer does not
    distinguish case there.
    """
    stages = [Stage()]
    section: Optional[List[str]] = None
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        match = re.match(r"%([A-Za-z]+)\b(.*)", line)
        if match:
            section = []
            stages[-1].sections.append((match.group(1).lower(), match.group(2).strip(), section, number))
            continue
        header = re.match(r"\s*([A-Za-z][A-Za-z0-9_-]*)\s*:(.*)", line)
        if header and header.group(1).lower() == "bootstrap" and (section is not None):
            stages.append(Stage())      # a new stage begins
            section = None
        if section is not None:
            section.append(line)
            continue
        if not stripped or stripped.startswith("#"):
            continue
        if header:
            stages[-1].header.append((header.group(1).lower(), header.group(2).strip(), number))
        else:
            stages[-1].header.append(("", stripped, number))    # not a key: reported by `read`
    return stages


def read(path: os.PathLike | str) -> Tuple[str, List[Stage]]:
    """Read *path* and make sure it is a definition file.

    ``apptainer build`` also takes an image or a folder in the place of the
    definition file; walls passes on a definition only.

    Raises
    ------
    DefinitionError
        If it is not a regular text file with a ``Bootstrap:`` header.
    """
    path = str(path)
    if not os.path.isfile(path):
        raise DefinitionError(f"{path} is not a file")
    if os.path.getsize(path) > MAX_BYTES:
        raise DefinitionError(f"{path} is larger than a definition file can sensibly be")
    with open(path, "rb") as fh:
        data = fh.read(MAX_BYTES + 1)
    if b"\0" in data:
        raise DefinitionError(f"{path} is not a definition file (it is not text; walls builds from "
                              "definition files only, not from an image)")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DefinitionError(f"{path} is not a definition file (it is not UTF-8 text)") from exc
    stages = parse(text)
    for stage in stages:
        stray = [(v, n) for k, v, n in stage.header if not k]
        if stray:
            raise DefinitionError(f"{path}, line {stray[0][1]}: not a 'Key: value' header line")
        if not stage.get("bootstrap"):
            raise DefinitionError(f"{path} is not a definition file (no 'Bootstrap:' header)")
    return text, stages


def visible(text: str) -> str:
    """*text* with every control character but the line break made visible."""
    out = []
    for ch in text:
        if ch == "\n" or ch == "\t" or ch.isprintable():
            out.append(ch)
        else:
            out.append(f"\\x{ord(ch):02x}" if ord(ch) < 256 else f"\\u{ord(ch):04x}")
    return "".join(out)


def host_reach(stages: List[Stage]) -> List[str]:
    """What in a definition reaches the host directly, one line each.

    These are refused in a definition file a box wrote, whatever the user
    says: a bootstrap that is not a registry, a ``From:`` that names a local
    path, the sections `HOST_SECTIONS`, and a header value with a template
    variable (its value is not known here).
    """
    found: List[str] = []
    for index, stage in enumerate(stages, 1):
        where = f"stage {index}: " if len(stages) > 1 else ""
        for key, value, number in stage.header:
            if "{{" in value:
                found.append(f"{where}line {number}: the header '{key}' has a template variable ({{{{ }}}})")
            if key == "bootstrap" and value.lower() not in REGISTRY_BOOTSTRAPS:
                found.append(f"{where}line {number}: 'Bootstrap: {visible(value)}' (only "
                             f"{', '.join(REGISTRY_BOOTSTRAPS)} fetch from a registry and read nothing here)")
            if key == "from" and re.match(r"[/.~]|[A-Za-z]:\\\\|file:", value):
                found.append(f"{where}line {number}: 'From: {visible(value)}' names a path on this machine")
        for name, _args, _lines, number in stage.sections:
            if name in HOST_SECTIONS:
                found.append(f"{where}line {number}: the section %{name} "
                             + ("runs on the host, outside any container" if name in ("setup", "pre")
                                else "copies files from the host into the image"))
    return found


def host_sources(stages: List[Stage]) -> List[Tuple[str, str]]:
    """The host paths a definition copies or starts from, as ``(what, path as written)``.

    ``%files from <stage>`` copies from another stage, not from the host,
    and is left out.
    """
    found: List[Tuple[str, str]] = []
    for stage in stages:
        bootstrap = (stage.get("bootstrap") or "").lower()
        source = stage.get("from")
        if source and bootstrap not in REGISTRY_BOOTSTRAPS + ("scratch", "debootstrap", "yum", "zypper", "arch", "busybox"):
            found.append((f"From ({bootstrap})", source))
        for name, args, lines, _number in stage.sections:
            if name == "files" and args.lower().startswith("from "):
                continue
            if name in ("files", "appfiles"):
                for line in lines:
                    words = line.split()
                    if words and not words[0].startswith("#"):
                        found.append((f"%{name}", words[0]))
    return found


def box_writable_sources(stages: List[Stage], folder: str,
                         place: Callable[[str], Optional[str]]) -> List[str]:
    """The host sources of a definition that lie where a box can write, one line each.

    Parameters
    ----------
    folder
        The folder the build runs in: relative sources are taken from it.
    place
        Says in which place a box can write a path lies, if any.
    """
    found: List[str] = []
    for what, written in host_sources(stages):
        if "{{" in written:
            found.append(f"{what}: {visible(written)} has a template variable; walls cannot tell what it names")
            continue
        path = os.path.normpath(os.path.join(folder, os.path.expanduser(written)))
        candidates = [path]
        if any(c in path for c in "*?["):
            candidates = [re.split(r"[*?\[]", path, maxsplit=1)[0].rstrip("/") or "/", *glob.glob(path)]
        for candidate in candidates:
            where = place(candidate)
            if where:
                found.append(f"{what}: {visible(written)} is in {where}, a folder a box can write to")
                break
    return found
