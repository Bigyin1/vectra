"""Stable file precedence within component and compiler-directive boundaries."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.config import Ordering, SingleUnitOptions
from ....api.errors import InvalidPackage
from ...log_sections import source_location
from ..manifest import HEADER_SUFFIXES
from . import debug
from .compiler import user_packages
from .directives import active_barriers

if TYPE_CHECKING:
    from pathlib import Path

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs, InputLocation


@dataclass(frozen=True)
class Constraint:
    before: InputLocation
    after: InputLocation
    reason: str

    def describe(self) -> str:
        first, second = self.before, self.after
        return f"{self.reason} ({first.describe()} before {second.describe()})"


def package_order(
    sources: SourceList,
    edges: list[Constraint],
    compiled: CompiledInputs,
    options: SingleUnitOptions,
) -> tuple[Path, ...]:
    """Move only package providers, and only as far as their first consumer."""
    files = sources.files
    positions = {path: i for i, path in enumerate(files)}
    if not any(positions[e.before.owner] > positions[e.after.owner] for e in edges):
        return files

    blocks = {path: block for block in sources._order for path in block.files}
    pinned = sorted((positions[path], path) for path in active_barriers(compiled))
    graph = nx.DiGraph()
    for edge in edges:
        first, second = edge.before.owner, edge.after.owner
        if first == second or graph.has_edge(first, second):
            continue
        block = blocks.get(first)
        same_block = block is blocks.get(second)
        mode = block.ordering if block and block.ordering else options.ordering
        if same_block and mode is Ordering.NONE:
            continue
        if positions[first] > positions[second]:
            _check_move(edge, positions, pinned, same_block=same_block)
        graph.add_edge(first, second, reason=edge.describe())
    debug.constraints(files, graph.edges(data="reason"))
    _check_headers(graph, files, positions, compiled)
    return _ordered_files(graph, files, positions)


def _check_move(
    edge: Constraint,
    positions: dict[Path, int],
    pinned: list[tuple[int, Path]],
    *,
    same_block: bool,
) -> None:
    start, end = positions[edge.after.owner], positions[edge.before.owner]
    boundary = "a component boundary"
    if same_block:
        i = bisect_left(pinned, start, key=lambda item: item[0])
        if i == len(pinned) or pinned[i][0] > end:
            return
        boundary = f"a compiler directive in {source_location(pinned[i][1])}"
    raise InvalidPackage(
        f"Single-unit order conflicts with {boundary}: {edge.describe()}. "
        "Check the explicit order in sources.yaml."
    )


def _standalone_headers(files: tuple[Path, ...], compiled: CompiledInputs) -> list[int]:
    """Headers declaring active packages are themselves sortable package inputs."""
    headers = {path: i for i, path in enumerate(files) if path.suffix in HEADER_SUFFIXES}
    if headers:
        for package in user_packages(compiled.model).values():
            if location := compiled.location(package.location):
                headers.pop(location.owner, None)
    return list(headers.values())


def _check_headers(
    graph: nx.DiGraph,
    files: tuple[Path, ...],
    positions: dict[Path, int],
    compiled: CompiledInputs,
) -> None:
    """A standalone header may supply macros to any later package."""
    indices = _standalone_headers(files, compiled)
    if not indices:
        return
    for provider, user, reason in graph.edges(data="reason"):
        # A move up to the importing header itself is always allowed here.
        start = bisect_right(indices, positions[user])
        stop = bisect_left(indices, positions[provider])
        for index in indices[start:stop]:
            header = files[index]
            if header in graph and nx.has_path(graph, provider, header):
                continue
            raise InvalidPackage(
                f"Cannot move a package across compiled header {source_location(header)}: "
                f"{reason}. Put the header before the first user or set the package order "
                "explicitly in sources.yaml."
            )


def _ordered_files(
    graph: nx.DiGraph, files: tuple[Path, ...], positions: dict[Path, int]
) -> tuple[Path, ...]:
    # Propagate each consumer's position back through its prerequisites.
    earliest = {path: positions[path] for path in graph}
    try:
        for path in reversed(tuple(nx.topological_sort(graph))):
            for provider in graph.predecessors(path):
                earliest[provider] = min(earliest[provider], earliest[path])
    except nx.NetworkXUnfeasible as error:
        cycle = "\n".join(graph.edges[a, b]["reason"] for a, b in nx.find_cycle(graph))
        raise InvalidPackage(
            f"Cycle in single-unit order\n{cycle}\n"
            "Check the dependencies and reorder the explicit paths in sources.yaml."
        ) from error

    # Files outside the package graph keep their slots relative to each consumer.
    groups: dict[int, list[Path]] = defaultdict(list)
    for path in nx.lexicographical_topological_sort(
        graph, key=lambda p: (earliest[p], positions[p])
    ):
        groups[earliest[path]].append(path)
    return tuple(
        path
        for index, file in enumerate(files)
        for path in (groups[index] if file in graph else (file,))
    )
