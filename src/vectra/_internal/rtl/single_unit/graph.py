"""Stable file precedence within component and compiler-directive boundaries."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.config import Ordering, SingleUnitOptions
from ....api.errors import InvalidPackage
from ....api.rtl import SourceOrderBlock
from ...log_sections import source_location

if TYPE_CHECKING:
    from pathlib import Path

    from ....api.rtl import SourceList
    from .compiler import InputLocation


@dataclass(frozen=True)
class Constraint:
    before: InputLocation
    after: InputLocation
    reason: str

    def describe(self) -> str:
        first, second = self.before, self.after
        return f"{self.reason} ({first.describe()} before {second.describe()})"


def source_blocks(sources: SourceList) -> tuple[SourceOrderBlock, ...]:
    if not sources._order:
        return (SourceOrderBlock(sources.files, sources.files),)
    owners = {path: index for index, block in enumerate(sources._order) for path in block.files}
    groups: dict[int, list[Path]] = defaultdict(list)
    for path in sources.files:
        groups[owners.get(path, len(sources._order))].append(path)
    blocks = [
        replace(block, files=tuple(groups.get(index, ())))
        for index, block in enumerate(sources._order)
        if index in groups
    ]
    if unknown := groups.get(len(sources._order)):
        blocks.append(SourceOrderBlock(tuple(unknown), tuple(unknown)))
    return tuple(blocks)


class FileOrder:
    """Precedence constraints and the tie-break order for files that can move."""

    def __init__(
        self, sources: SourceList, barriers: frozenset[Path], options: SingleUnitOptions
    ) -> None:
        blocks = source_blocks(sources)
        self.files = sources.files
        self.modes = tuple(block.ordering or options.ordering for block in blocks)
        self.components = {
            path: index for index, block in enumerate(blocks) for path in block.files
        }
        self.barriers = barriers
        self.regions = _regions(blocks, barriers)
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from(sources.files)

    def add(self, edge: Constraint) -> None:
        first, second = edge.before.owner, edge.after.owner
        component = self.components[first]
        if component == self.components[second] and self.modes[component] is Ordering.NONE:
            return
        if first == second:
            return
        reason = edge.describe()
        if self.regions[first] > self.regions[second]:
            boundary = self._boundary(first, second)
            raise InvalidPackage(
                f"Single-unit order conflicts with {boundary}: {reason}. "
                "Check the explicit order in sources.yaml."
            )
        if not self.graph.has_edge(first, second):
            self.graph.add_edge(first, second, reason=reason)

    def _boundary(self, first: Path, second: Path) -> str:
        if self.components[first] != self.components[second]:
            return "a component boundary"
        barrier = next(
            path
            for path in self.files
            if path in self.barriers
            and self.regions[second] <= self.regions[path] <= self.regions[first]
        )
        return f"a compiler directive in {source_location(barrier)}"

    def files_in_order(self) -> tuple[Path, ...]:
        priority = {path: index for index, path in enumerate(self.files)}
        if all(priority[first] < priority[second] for first, second in self.graph.edges) and all(
            self.regions[first] <= self.regions[second] for first, second in pairwise(self.files)
        ):
            return self.files
        earliest = self._earliest_consumers(priority)
        return tuple(
            nx.lexicographical_topological_sort(
                self.graph, key=lambda path: (self.regions[path], earliest[path], priority[path])
            )
        )

    def _earliest_consumers(self, priority: dict[Path, int]) -> dict[Path, int]:
        earliest = priority.copy()
        try:
            # Give a prerequisite its earliest consumer's priority so unrelated
            # files do not get moved ahead of a blocked consumer.
            for path in reversed(tuple(nx.topological_sort(self.graph))):
                for provider in self.graph.predecessors(path):
                    earliest[provider] = min(earliest[provider], earliest[path])
        except nx.NetworkXUnfeasible as error:
            reasons = [
                self.graph.edges[first, second]["reason"]
                for first, second in nx.find_cycle(self.graph)
            ]
            cycle = "\n".join(reasons)
            raise InvalidPackage(
                f"Cycle in single-unit order\n{cycle}\n"
                "Check the dependencies and reorder the explicit paths in sources.yaml."
            ) from error
        return earliest


def _regions(blocks: tuple[SourceOrderBlock, ...], barriers: frozenset[Path]) -> dict[Path, int]:
    regions = {}
    region = 0
    for block in blocks:
        for path in block.files:
            if path in barriers:
                region += 1
                regions[path] = region
                region += 1
            else:
                regions[path] = region
        region += 1
    return regions
