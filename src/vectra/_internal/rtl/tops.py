"""Check that declared tops are present in a component's selected RTL inputs."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from .manifest import HDL_SUFFIXES
from .syntax import read_source, source_tokens, unconditional_definitions, unit_name

if TYPE_CHECKING:
    from ...api.records import Ref
    from ...api.rtl import SourceList


def validate_tops(sources: SourceList, ref: Ref, manifest: Path) -> None:
    """Find literal design-unit declarations without running an EDA tool."""
    missing = {top.removeprefix("\\") for top in sources.tops}
    if not missing:
        return
    for name in _design_units(sources):
        missing.discard(name)
        if not missing:
            return
    names = ", ".join(repr(top) for top in sources.tops if top.removeprefix("\\") in missing)
    raise InvalidPackage(
        f"No RTL declarations for {names} in the selected sources of {ref}. "
        f"Check the selected target's tops and source paths in {manifest}."
    )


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
    """Identify local benches from filenames and literal declarations."""
    tops = []
    for path in files:
        if path.suffix not in HDL_SUFFIXES:
            continue
        stem = path.stem.casefold()
        if stem != "tb" and not stem.startswith("tb_") and not stem.endswith("_tb"):
            continue
        names = [
            name for kind, name in unconditional_definitions(read_source(path)) if kind != "package"
        ]
        if path.stem in names:
            tops.append(path.stem)
        elif len(names) == 1:
            tops.extend(names)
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
