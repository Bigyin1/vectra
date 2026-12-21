"""Read the inputs selected for one tool invocation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from frozendict import frozendict

from ..errors import InvalidPackage
from ..package import Package
from ..records import Ref
from .dependencies import Dependencies

if TYPE_CHECKING:
    from ..catalog import Graph


@dataclass(frozen=True, kw_only=True)
class Context:
    """Inputs shared by a transformation and development tools."""

    ref: Ref
    dev: bool = False
    _resolve: Callable[[], Graph] = field(repr=False)
    _directory: Path | None = field(default=None, repr=False)

    @cached_property
    def _graph(self) -> Graph:
        return self._resolve()

    @property
    def recipe_dir(self) -> Path:
        """Directory of a working recipe. Published packages have no working tree."""
        if self._directory is None:
            raise InvalidPackage(f"{self.ref} has no working recipe directory")
        return self._directory

    @cached_property
    def options(self) -> Mapping[str, str]:
        """Conan options selected for this package."""
        return frozendict(self._graph.options(self.ref))

    @cached_property
    def dependencies(self) -> Dependencies:
        """Regular requirements and any enabled development inputs."""
        return Dependencies(self._graph, upstream=False)

    @cached_property
    def upstream(self) -> Dependencies:
        """Direct results from earlier stages, selected explicitly by the recipe."""
        return Dependencies(self._graph, upstream=True)

    def is_ancestor(self, ancestor: Package | Ref, descendant: Package | Ref) -> bool:
        """Check strict ancestry across both groups without fetching artifacts."""
        graph = self._graph
        source = ancestor.ref if isinstance(ancestor, Package) else ancestor
        destination = descendant.ref if isinstance(descendant, Package) else descendant
        if source == graph.root_ref:
            return False
        target = graph.resolve_ref(source)
        children = graph.dependencies(
            None if destination == graph.root_ref else graph.resolve_ref(destination)
        )
        return any(item.ref == target for item in graph.walk(child.ref for child in children))

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""
