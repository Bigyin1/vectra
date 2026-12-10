"""Find and order SystemVerilog package files within one component."""

from __future__ import annotations

import logging
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from itertools import chain
from pathlib import Path
from typing import cast

from ...api.errors import InvalidPackage
from .manifest import HEADER_SUFFIXES
from .syntax import read_source, source_tokens, unit_name

_CONDITIONAL_START = {"`ifdef", "`ifndef"}
_MACRO_DIRECTIVES = {"`define", "`undef"}


def _scan_source(path: Path) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    text = read_source(path)
    is_header = path.suffix in HEADER_SUFFIXES
    if "package" not in text and "::" not in text and not is_header:
        return (), (), False
    tokens = tuple(source_tokens(text, keep_defines=is_header))
    declarations = tuple(
        name
        for index, keyword in enumerate(tokens)
        if keyword == "package" and (name := unit_name(iter(tokens[index + 1 : index + 3])))
    )
    macro_header = is_header and not declarations and not _MACRO_DIRECTIVES.isdisjoint(tokens)
    return declarations, _unconditional_references(tokens), macro_header


def _unconditional_references(tokens: tuple[str, ...]) -> tuple[str, ...]:
    depth = 0
    references = []
    for previous, name, following in zip(("", *tokens), tokens, tokens[1:], strict=False):
        if name in _CONDITIONAL_START:
            depth += 1
        elif name == "`endif":
            depth = max(0, depth - 1)
        elif depth == 0 and following == "::" and previous != "::":
            references.append(name.removeprefix("\\"))
    return tuple(references)


def order_sources(files: tuple[Path, ...]) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Order package files before their users within one component."""
    dependencies, package_paths, macro_headers = _source_dependencies(files)
    if not package_paths:
        return files, ()

    packages = _topological_order({path: dependencies[path] for path in package_paths})
    ordered = _place_packages(files, packages, dependencies)
    if macro_headers and _header_sections(files, macro_headers) != _header_sections(
        ordered, macro_headers
    ):
        logging.getLogger(__name__).warning(
            "Keeping the declared RTL source order because sorting packages would cross a "
            "header with a `define or `undef directive in %s",
            ", ".join(str(path) for path in files if path in macro_headers),
        )
        return files, tuple(package_paths)

    package_set = set(packages)
    return ordered, tuple(path for path in ordered if path in package_set)


def _source_dependencies(
    files: tuple[Path, ...],
) -> tuple[dict[Path, tuple[Path, ...]], list[Path], set[Path]]:
    candidates: dict[str, set[Path]] = defaultdict(set)
    references: dict[Path, tuple[str, ...]] = {}
    package_paths: list[Path] = []
    macro_headers: set[Path] = set()
    for path in files:
        declarations, used, macro_header = _scan_source(path)
        if macro_header:
            macro_headers.add(path)
        references[path] = used
        if not declarations:
            continue
        package_paths.append(path)
        for package in declarations:
            candidates[package].add(path)

    if not package_paths:
        return {}, package_paths, macro_headers

    # Guarded headers can declare packages. Only use unambiguous providers for ordering.
    providers = {name: next(iter(paths)) for name, paths in candidates.items() if len(paths) == 1}
    dependencies = {
        path: tuple(
            providers[name] for name in names if name in providers and providers[name] != path
        )
        for path, names in references.items()
    }
    return dependencies, package_paths, macro_headers


def _header_sections(files: tuple[Path, ...], headers: set[Path]) -> dict[Path, int]:
    """Identify the section of each file delimited by macro headers."""
    sections = {}
    section = 0
    for path in files:
        section += path in headers
        sections[path] = section
    return sections


def _place_packages(
    files: tuple[Path, ...],
    packages: tuple[Path, ...],
    dependencies: dict[Path, tuple[Path, ...]],
) -> tuple[Path, ...]:
    package_set = set(packages)
    slots = iter(packages)
    positions = {
        next(slots) if path in package_set else path: index for index, path in enumerate(files)
    }
    other_files = [path for path in files if path not in package_set]
    # Visit users first so each earlier position propagates to all prerequisites.
    for path in chain(other_files, reversed(packages)):
        for dependency in dependencies[path]:
            positions[dependency] = min(positions[dependency], positions[path])

    # Stable ties put a package before its users at the same position.
    return tuple(sorted(chain(packages, other_files), key=positions.__getitem__))


def _topological_order(dependencies: dict[Path, tuple[Path, ...]]) -> tuple[Path, ...]:
    graph = TopologicalSorter(dependencies)
    try:
        graph.prepare()
    except CycleError as error:
        cycle = " -> ".join(map(str, cast(list[Path], error.args[1])))
        raise InvalidPackage(f"Cycle between SystemVerilog package files: {cycle}") from error

    paths = tuple(dependencies)
    positions = {path: position for position, path in enumerate(paths)}
    ready = [positions[path] for path in graph.get_ready()]
    heapify(ready)
    ordered = []
    while ready:
        path = paths[heappop(ready)]
        ordered.append(path)
        graph.done(path)
        for newly_ready in graph.get_ready():
            heappush(ready, positions[newly_ready])
    return tuple(ordered)
