"""Find and order SystemVerilog package files within one component."""

from __future__ import annotations

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from itertools import chain
from pathlib import Path
from typing import cast

from ...api.errors import InvalidPackage
from .syntax import read_source, source_tokens, unit_name


def _declared_and_referenced(path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    text = read_source(path)
    if "package" not in text and "::" not in text:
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


def order_sources(files: tuple[Path, ...]) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Order package files before their users within one component."""
    candidates: dict[str, set[Path]] = defaultdict(set)
    references: dict[Path, tuple[str, ...]] = {}
    package_paths = []
    for path in files:
        declarations, used = _declared_and_referenced(path)
        references[path] = used
        if not declarations:
            continue
        package_paths.append(path)
        for package in declarations:
            candidates[package].add(path)

    if not package_paths:
        return files, ()

    # Guarded headers can declare packages. Only use unambiguous providers for ordering.
    providers = {name: next(iter(paths)) for name, paths in candidates.items() if len(paths) == 1}
    dependencies = {
        path: tuple(
            providers[name] for name in names if name in providers and providers[name] != path
        )
        for path, names in references.items()
    }
    packages = _topological_order({path: dependencies[path] for path in package_paths})
    ordered = _place_packages(files, packages, dependencies)
    package_set = set(packages)
    return ordered, tuple(path for path in ordered if path in package_set)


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
