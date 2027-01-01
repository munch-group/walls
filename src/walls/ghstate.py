"""What a change of the settings does to read-only GitHub (`walls.ghread`).

``github.read`` needs other settings to be so and not otherwise: the
network, the list of hosts, the variables and the folders a box gets.  The
menu and the typed commands ask here, before they write a change, whether a
box would still start after it, and whether the change brings GitHub into
force.  No program is run and nothing is sent: that the login works, and
that a box gets a process namespace of its own, is found out at the start.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config as C
from . import ghread as G

#: The modes of ``github.read`` beside ``off``.
MODES = ("public", "own", "list")

#: The obstacle of a machine without ``gh``, in a few words.
NO_GH = "no gh was found on this machine to take your GitHub login from"


@dataclass
class State:
    """Read-only GitHub under one configuration."""

    mode: str
    #: Whether it counts with the network a box has (see `ghread.in_force`).
    in_force: bool = False
    obstacles: List[G.Obstacle] = field(default_factory=list)

    @property
    def works(self) -> bool:
        """Whether a box would read GitHub, as far as the settings show."""
        return self.mode != "off" and self.in_force and not self.obstacles


@dataclass
class Effect:
    """What a change does: see `effect`."""

    before: State
    after: State
    #: The obstacles for which the change is refused.
    refused: List[G.Obstacle] = field(default_factory=list)
    #: Whether GitHub comes into force by it, or in another mode.
    brings: bool = False


def look(cfg: C.Config, folder: Optional[str], mode: Optional[str] = None,
         environ: Optional[Dict[str, str]] = None) -> State:
    """The state of read-only GitHub for *cfg*.

    Parameters
    ----------
    cfg
        The settings in effect (`config.effective`).
    folder
        The walled folder, or None for the settings of all folders: the
        folder itself and the host ``PATH`` are then not looked at.
    mode
        Look at this mode of ``github.read`` in place of the one of *cfg*.
    """
    environ = dict(os.environ if environ is None else environ)
    if mode is not None:
        cfg = copy.deepcopy(cfg)
        cfg["github"]["read"] = mode
    mode = cfg["github"]["read"]
    if mode == "off":
        return State("off")
    from . import launch as L

    here = Path(os.path.realpath(folder)) if folder is not None else Path("/no-walled-folder")
    probe = cfg
    if folder is None or mode == "public":      # public: what the box sees does not matter, only that it starts
        probe = copy.deepcopy(cfg)
        probe["path"]["mount_host_path"] = False
    mounts = L.work_out_mounts(probe, here, environ, keep_going=True)
    out: List[G.Obstacle] = []
    network = cfg["apptainer"].get("network", "host")
    if network == "relay" and not cfg["apptainer"]["private_pid"]:
        out.append(G.Obstacle("apptainer.private_pid", L.RELAY_SHARED_PID,
                              "a box would share this machine's processes (apptainer.private_pid is off)", other=True))
    out += [G.Obstacle(key, why, why, (entry,), other=True) for key, entry, why in mounts.refused]
    seen = [*mounts.asked, *(("path.mount_host_path", p, p) for p in mounts.path_mounts),
            ("the box home", cfg["paths"]["home"], os.path.realpath(L.expand(cfg["paths"]["home"])))]
    if folder is not None:
        seen.insert(0, ("", str(here), str(here)))
    out += G.in_the_way(cfg, environ, seen, cfg["shell"]["env_pass"], cfg["network"]["allow"])
    if mode != "public":
        try:
            _source, checked = G.login_source(cfg, environ)
        except G.SetupError as exc:
            out.append(G.Obstacle("", str(exc), NO_GH))
        else:
            writable = [*([str(here)] if folder is not None else []), *map(str, mounts.rw)]
            out += G.written_by_a_box(checked, cfg, writable)
        if not cfg["github"]["login"]:
            out.append(G.Obstacle("github.login", "github.read is on, but github.login is not set.",
                                  "walls was not told which GitHub account your login belongs to"))
    return State(mode, G.in_force(cfg), out)


#: The settings whose obstacles a typed command is refused for.  What lies on
#: this machine (gh, openssl, the token file) and the account may be put right
#: afterwards or elsewhere: the start of a box names it.
_TYPED = ("apptainer.network", "network.allow", "shell.env_pass", "mounts.ro", "mounts.rw", "path.mount_host_path")


def for_typed(obstacle: G.Obstacle) -> bool:
    """Whether a typed command is refused for *obstacle*."""
    return obstacle.key in _TYPED and not obstacle.other


def _parts(obstacles: List[G.Obstacle]) -> List[Tuple[str, str]]:
    return [part for o in obstacles for part in o.parts]


def effect(raw: C.Config, edit: Callable[[C.Config], Any], folder: Optional[str],
           counts: Callable[[G.Obstacle], bool] = lambda o: True) -> Effect:
    """What *edit*, a change of the config file *raw*, does to read-only GitHub in *folder*.

    It is refused when it chooses a mode that has an obstacle, when it adds
    an obstacle to the mode that holds, or when it brings a mode that has
    one into force.  A change that leaves an obstacle where it was, or takes
    one of several away, is not refused, and neither is one after which the
    mode is not in force (``public`` without the relay): such a box starts.

    Parameters
    ----------
    edit
        Changes the dictionary it is given; *raw* itself is left alone.
    counts
        Which obstacles count.
    """
    after_cfg = C.effective_after(raw, edit, folder)
    if after_cfg["github"]["read"] == "off":
        return Effect(State(C.effective(raw, folder)["github"]["read"]), State("off"))
    before, after = look(C.effective(raw, folder), folder), look(after_cfg, folder)
    known = _parts(before.obstacles)
    chosen = after.mode != before.mode
    entered = after.in_force and not before.in_force
    refused = [o for o in after.obstacles
               if after.in_force and counts(o) and (chosen or entered or any(part not in known for part in o.parts))]
    return Effect(before, after, refused, brings=chosen or (after.works and not before.works))
