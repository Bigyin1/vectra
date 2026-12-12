"""Stable file precedence within component and compiler-directive boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.config import Ordering, SingleUnitOptions
from ....api.errors import InvalidPackage
from ...log_sections import source_location
from .headers import source_blocks

if TYPE_CHECKING:
    from pathlib import Path

    from ....api.rtl import SourceList, SourceOrderBlock
    from .macros import MacroLocation


@dataclass(frozen=True)
class Constraint:
    before: MacroLocation
    after: MacroLocation
    reason: str

    def describe(self) -> str:
        first, second = self.before, self.after
        return f"{self.reason} ({first.describe()} before {second.describe()})"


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
        self.explicit: set[Path] = set()
        self.graph = nx.DiGraph()
        self.graph.add_nodes_from(sources.files)
        self._add_literals(blocks, options)

    def full_order(self, path: Path) -> bool:
        return self.modes[self.components[path]] is Ordering.FULL

    def _add_literals(
        self, blocks: tuple[SourceOrderBlock, ...], options: SingleUnitOptions
    ) -> None:
        for block in blocks:
            literals = tuple(path for path in block.literals(options) if path in self.graph)
            self.explicit.update(literals)
            for first, second in pairwise(literals):
                reason = (
                    f"explicit order puts {source_location(first)} before {source_location(second)}"
                )
                self._add(first, second, reason)

    def add(self, edge: Constraint, *, package: bool = False) -> None:
        first, second = edge.before.owner, edge.after.owner
        if self.components[first] == self.components[second]:
            mode = self.modes[self.components[first]]
            if mode is Ordering.NONE or (mode is Ordering.PACKAGES and not package):
                return
        self._add(first, second, edge.describe())

    def _add(self, first: Path, second: Path, reason: str) -> None:
        if first == second:
            return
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

    def constrained(self, first: Path, second: Path, *, conditional: bool) -> bool:
        if self.components[first] != self.components[second] or not self.full_order(first):
            return True
        if first in self.explicit and second in self.explicit:
            return True
        # An inferred package edge cannot decide which branch an engineer intended.
        if conditional:
            return False
        return bool(
            nx.has_path(self.graph, first, second) or nx.has_path(self.graph, second, first)
        )

    def conflicts(self, first: Path, second: Path) -> bool:
        """Would an optional constraint contradict a boundary or a required edge?"""
        return self.regions[first] > self.regions[second] or bool(
            nx.has_path(self.graph, second, first)
        )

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
