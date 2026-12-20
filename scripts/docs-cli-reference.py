#!/usr/bin/env python
"""
Write the command line reference page from the command line itself.

The commands are read out of click rather than described by hand, so the page
cannot drift from the tool: a command added, an option renamed or a piece of
help reworded shows up here by rerunning this. Run it from the repository root,
or through ``scripts/docs-build-render.sh``, which does it before rendering.

    python scripts/docs-cli-reference.py
"""

from __future__ import annotations

import html
import inspect
import sys
from pathlib import Path
from typing import List, Tuple

import click

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from walls.cli import walls                                    # noqa: E402

PAGE = Path(__file__).resolve().parent.parent / "docs" / "pages" / "cli.qmd"

PREAMBLE = """---
title: Command line
# Help text is prose, not markdown. With pandoc's `smart` extension on, the two
# hyphens of an option such as --global would be rendered as a dash.
from: markdown-smart
---

Every command, as `walls --help` reports it.

Without a subcommand, `walls` runs [`walls run`](#walls-run): `walls`,
`walls /data/ref` and `walls --ro /data/ref -- claude` all start a box in the
current folder. Everything after `--` is the command to run in the box instead
of an interactive bash.

::: {.callout-note collapse="true" title="Where settings come from"}
Settings are kept in `~/.walls/config.toml` (or under `$WALLS_HOME`), never in
the walled folder itself. A command that changes a setting applies it to the
current folder unless it is given `--folder DIR` or `--global`. The settings of
a folder are laid over the global ones, which are laid over the built-in
defaults, and lists from both levels are combined.
[`walls config show --effective`](#walls-config-show) prints the result.
:::
"""

#: Characters pandoc would take for markup in text that is meant literally.
_MARKUP = "\\[]*~$<"


#: Earlier names of commands that are kept working; they are not listed on the page.
EARLIER_NAMES = {"walls pull"}


def plain(text: str) -> str:
    """
    Keep help text meaning what it says once markdown gets hold of it.

    Help is written as prose, not as markdown, so a square bracket in it is a
    square bracket and a ``*`` is an asterisk. Backticks are left alone, and so
    is what stands between a pair of them: the help uses them around commands,
    which is what they mean in markdown too.

    Parameters
    ----------
    text :
        Help text as click holds it.

    Returns
    -------
    :
        The same, with the characters markdown would take for its own escaped.
    """
    parts = text.split("`")
    if len(parts) % 2 == 0:            # an unpaired backtick: no code spans
        parts = [text.replace("`", "\\`")]
    return "`".join(
        part if i % 2 else "".join("\\" + c if c in _MARKUP else c for c in part)
        for i, part in enumerate(parts)
    )


def cell(text: str) -> str:
    """
    Help text as one cell of a table.

    Parameters
    ----------
    text :
        Help text.

    Returns
    -------
    :
        The same on one line, with any pipe escaped: an unescaped one would end
        the cell and shift every column after it.
    """
    return plain(" ".join(text.split())).replace("|", "\\|")


def code_cell(text: str) -> str:
    """
    Literal text as one cell of a table, in a code span.

    Parameters
    ----------
    text :
        Text to show as code, such as the spelling of an option.

    Returns
    -------
    :
        The code span. Text with a pipe in it is written as an HTML element
        with the pipe as a character reference: a pipe ends the cell even
        inside backticks, and a backslash before it would be shown.
    """
    if "|" not in text:
        return f"`{text}`"
    return f"<code>{html.escape(text).replace('|', '&#124;')}</code>"


def anchor(name: str) -> str:
    """
    The heading id one command is linked by.

    Parameters
    ----------
    name :
        Full command name, such as ``walls config set``.

    Returns
    -------
    :
        The id, with the spaces turned into hyphens.
    """
    return name.replace(" ", "-")


def prose(command: click.Command) -> str:
    """
    A command's help, as paragraphs.

    Click rewraps help text, except for a paragraph that begins with a line
    holding only ``\\b``, which it prints as written. Such a paragraph (a list
    of examples or of keys) is kept as a code block here, and the others become
    ordinary paragraphs.

    Parameters
    ----------
    command :
        Command to describe.

    Returns
    -------
    :
        Its help text, dedented and with the paragraph breaks kept. Empty when
        the command has none.
    """
    text = inspect.cleandoc(command.help or "").split("\f")[0]
    out: List[str] = []
    for paragraph in text.split("\n\n"):
        lines = [line.rstrip() for line in paragraph.splitlines()]
        if lines and lines[0].strip() == "\b":
            out.append("\n".join(["```text", *lines[1:], "```"]))
        elif lines:
            out.append("\n".join(plain(line) for line in lines))
    return "\n\n".join(out)


def usage(command: click.Command, name: str) -> str:
    """
    The usage line, as click would print it.

    Parameters
    ----------
    command :
        Command to describe.
    name :
        Full command name.

    Returns
    -------
    :
        The line, without the leading ``Usage:``.
    """
    ctx = click.Context(command, info_name=name)
    return " ".join([name, *command.collect_usage_pieces(ctx)])


def options(command: click.Command) -> List[Tuple[str, str]]:
    """
    What a command takes, other than its arguments.

    Parameters
    ----------
    command :
        Command to describe.

    Returns
    -------
    :
        ``(spelling, help)`` for each option, in the order they were declared
        and spelled as click's own help spells them. ``--help`` is left out,
        being on everything and saying the same thing every time.
    """
    ctx = click.Context(command)
    out = []
    for param in command.params:
        if not isinstance(param, click.Option) or param.name == "help":
            continue
        record = param.get_help_record(ctx)
        if record is not None:
            out.append(record)
    return out


def arguments(command: click.Command) -> List[str]:
    """
    What a command takes positionally.

    Parameters
    ----------
    command :
        Command to describe.

    Returns
    -------
    :
        The argument names as the usage line spells them. Click carries no help
        for an argument, so what each one is belongs in the command's own help
        and is not invented here.
    """
    return [
        p.make_metavar(click.Context(command))
        if "ctx" in inspect.signature(p.make_metavar).parameters
        else p.make_metavar()
        for p in command.params
        if isinstance(p, click.Argument)
    ]


def walk(command: click.Command, name: str) -> List[Tuple[str, click.Command]]:
    """
    Every command in the tree, parents before children.

    Parameters
    ----------
    command :
        Command to start at.
    name :
        Its full name.

    Returns
    -------
    :
        ``(full_name, command)`` for the command and everything under it, in the
        order they should be read.
    """
    found = [(name, command)]
    if isinstance(command, click.Group):
        for child in sorted(command.commands):
            if f"{name} {child}" not in EARLIER_NAMES:
                found.extend(walk(command.commands[child], f"{name} {child}"))
    return found


def render(name: str, command: click.Command, depth: int) -> str:
    """
    One command's section of the page.

    Parameters
    ----------
    name :
        Full command name.
    command :
        Command to render.
    depth :
        How deep it sits, so that a subcommand is a subheading of its group.

    Returns
    -------
    :
        The section, ending in a blank line.
    """
    out = [f"{'#' * min(depth + 2, 5)} `{name}` {{#{anchor(name)}}}", ""]
    out += ["```console", usage(command, name), "```", ""]
    body = prose(command)
    if body:
        out += [body, ""]
    taken = arguments(command)
    if taken:
        out += [f"Takes {' and '.join(f'`{a}`' for a in taken)}.", ""]
    got = options(command)
    if got:
        out += ["| Option | |", "|---|---|"]
        out += [f"| {code_cell(spelling)} | {cell(help_)} |" for spelling, help_ in got]
        out += [""]
    if isinstance(command, click.Group):
        out += ["| Subcommand | |", "|---|---|"]
        for child in sorted(command.commands):
            sub = command.commands[child]
            if f"{name} {child}" in EARLIER_NAMES:
                continue
            out += [
                f"| [`{name} {child}`](#{anchor(f'{name} {child}')}) "
                f"| {cell(sub.get_short_help_str(limit=90))} |"
            ]
        out += [""]
    return "\n".join(out)


def main() -> int:
    """
    Write the page.

    Returns
    -------
    :
        Zero.
    """
    commands = walk(walls, "walls")
    sections = [PREAMBLE]
    for name, command in commands:
        sections.append(render(name, command, name.count(" ")))
    PAGE.write_text("\n".join(sections).rstrip("\n") + "\n", encoding="utf-8")
    print(f"wrote {PAGE} ({len(commands)} commands)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
