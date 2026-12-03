"""walls: wall in Claude Code agents to the current folder with Apptainer."""

try:
    from importlib.metadata import PackageNotFoundError, version

    __version__ = version("walls")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0+unknown"
