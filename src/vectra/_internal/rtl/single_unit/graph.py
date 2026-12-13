"""Stable package order inside each source group."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.errors import InvalidPackage
from ...log_sections import source_location
from . import debug
from .directives import active_barriers

if TYPE_CHECKING:
    from pathlib import Path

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
    files: tuple[Path, ...], edges: list[Constraint], compiled: CompiledInputs
) -> tuple[Path, ...]:
    """Move only package providers, and only as far as their first consumer."""
    positions = {path: i for i, path in enumerate(files)}
    if not any(positions[e.before.owner] > positions[e.after.owner] for e in edges):
        return files
    pinned = sorted((positions[path], path) for path in active_barriers(compiled))
    graph = nx.DiGraph()
    for edge in edges:
        first, second = edge.before.owner, edge.after.owner
        if first == second or graph.has_edge(first, second):
            continue
        if positions[first] > positions[second]:
            _check_move(edge, positions, pinned)
        graph.add_edge(first, second, reason=edge.describe())
    debug.constraints(files, graph.edges(data="reason"))
    return _ordered_files(graph, files, positions)


def _check_move(
    edge: Constraint,
    positions: dict[Path, int],
    pinned: list[tuple[int, Path]],
) -> None:
    start, end = positions[edge.after.owner], positions[edge.before.owner]
    i = bisect_left(pinned, start, key=lambda item: item[0])
    if i < len(pinned) and pinned[i][0] <= end:
        raise InvalidPackage(
            f"Single-unit order conflicts with a compiler directive in "
            f"{source_location(pinned[i][1])}: {edge.describe()}. "
            "Check the explicit order in sources.yaml."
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
