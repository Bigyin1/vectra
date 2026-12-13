"""Discover testbench names from the selected local files."""

from fnmatch import fnmatchcase
from pathlib import Path

from .manifest import HDL_SUFFIXES


def discover_testbench_tops(files: tuple[Path, ...], patterns: tuple[str, ...]) -> tuple[str, ...]:
    """Identify local bench tops by their source filenames."""
    globs = tuple(pattern.casefold() for pattern in patterns)
    tops = []
    for path in files:
        if path.suffix.lower() not in HDL_SUFFIXES:
            continue
        stem = path.stem.casefold()
        if any(fnmatchcase(stem, pattern) for pattern in globs):
            tops.append(path.stem)
    return tuple(dict.fromkeys(tops))
