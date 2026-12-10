"""Find and order SystemVerilog package files within one component."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from pathlib import Path
from typing import cast

from ...api.errors import InvalidPackage
from .syntax import read_source, source_tokens, unit_name


def _declared_and_referenced(path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    text = read_source(path)
    if "package" not in text:
        return (), ()
    tokens = tuple(source_tokens(text))
    declarations = tuple(
        name
        for index, keyword in enumerate(tokens)
        if keyword == "package" and (name := unit_name(iter(tokens[index + 1 : index + 3])))
    )
    references = tuple(
        name.removeprefix("\\")
        for previous, name, following in zip(("", *tokens), tokens, tokens[1:], strict=False)
        if following == "::" and previous != "::"
    )
    return declarations, references


def order_sources(
    files: tuple[Path, ...], *, header_suffixes: Collection[str]
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Order package files and preserve the declared order of other sources."""
    candidates: dict[str, set[Path]] = defaultdict(set)
    references: dict[Path, tuple[str, ...]] = {}
    for path in files:
        declarations, used = _declared_and_referenced(path)
        if not declarations:
            continue
        references[path] = used
        for package in declarations:
            candidates[package].add(path)

    # Guarded headers can declare packages. Only use unambiguous providers for ordering.
    providers = {name: next(iter(paths)) for name, paths in candidates.items() if len(paths) == 1}
    dependencies = {
        path: tuple(
            providers[name] for name in names if name in providers and providers[name] != path
        )
        for path, names in references.items()
    }
    package_files = _topological_order(dependencies)
    leading = tuple(
        path for path in files if path.suffix in header_suffixes and path not in references
    )
    return tuple(dict.fromkeys((*leading, *package_files, *files))), package_files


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
