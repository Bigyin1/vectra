"""Check that declared tops are present in a component's selected RTL inputs."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from dataclasses import replace
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from .manifest import HDL_SUFFIXES
from .syntax import read_source, source_tokens, unit_name

if TYPE_CHECKING:
    from ...api.records import Ref
    from ...api.rtl import SourceList


def validate_tops(sources: SourceList, ref: Ref, manifest: Path) -> None:
    """Find literal design-unit declarations without running an EDA tool."""
    missing = {top.removeprefix("\\") for top in sources.tops}
    if not missing:
        return
    for name in chain(_design_units(sources), _design_units_from_header_search(sources)):
        missing.discard(name)
        if not missing:
            return
    names = ", ".join(repr(top) for top in sources.tops if top.removeprefix("\\") in missing)
    raise InvalidPackage(
        f"No RTL declarations for {names} in the selected sources of {ref}. "
        f"Check the selected target's tops and source paths in {manifest}."
    )


def _design_units_from_header_search(sources: SourceList) -> Iterator[str]:
    # Only check inferred paths after the explicit paths fail to find a top.
    discovered = (
        header.parent.resolve()
        for block in sources._order
        for search in block.header_searches
        for header in search.files()
    )
    incdirs = tuple(dict.fromkeys(chain(sources.incdirs, discovered)))
    if incdirs != sources.incdirs:
        yield from _design_units(replace(sources, incdirs=incdirs))


def _design_units(sources: SourceList) -> Iterator[str]:
    requested = tuple(top.removeprefix("\\") for top in sources.tops)
    pending = deque((*sources.files, *_library_files(sources.vlibs, requested)))
    seen: set[Path] = set()
    while pending:
        path = pending.popleft().resolve()
        if path in seen:
            continue
        seen.add(path)
        text = read_source(path)
        if "`include" not in text and all(name not in text for name in requested):
            continue
        names, includes = _scan(text)
        yield from names
        pending.extend(_include_files((path.parent, *sources.incdirs), includes))


def _scan(text: str) -> tuple[list[str], list[str]]:
    tokens = source_tokens(text)
    names: list[str] = []
    includes: list[str] = []
    for keyword in tokens:
        if keyword == "extern":
            next(tokens, None)
        elif keyword in ("module", "macromodule", "program"):
            names.append(unit_name(tokens))
        elif keyword == "`include":
            argument = next(tokens, "")
            if argument.startswith('"'):
                includes.append(argument[1:-1])
    return names, includes


def discover_testbench_tops(files: tuple[Path, ...]) -> tuple[str, ...]:
    """Identify local bench tops by their source filenames."""
    tops = []
    for path in files:
        if path.suffix.lower() not in HDL_SUFFIXES:
            continue
        stem = path.stem.casefold()
        if stem == "tb" or stem.startswith("tb_") or stem.endswith("_tb"):
            tops.append(path.stem)
    return tuple(dict.fromkeys(tops))


def _include_files(directories: tuple[Path, ...], includes: list[str]) -> Iterator[Path]:
    for name in includes:
        for directory in directories:
            path = directory / name
            if path.is_file():
                yield path
                break


def _library_files(libraries: tuple[Path, ...], requested: tuple[str, ...]) -> Iterator[Path]:
    basenames = (name for name in requested if Path(name).name == name)
    filenames = [f"{name}{suffix}" for name in basenames for suffix in (".sv", ".v")]
    for library in libraries:
        if library.is_file():
            yield library
        else:
            candidates = (library / filename for filename in filenames)
            yield from (path for path in candidates if path.is_file())
