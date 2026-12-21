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
        """The shared Conan resolution for low-level queries and flow extensions."""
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
        """Runtime dependencies of the package."""
        return Dependencies(self._graph, scope="runtime")

    @cached_property
    def build_inputs(self) -> Dependencies:
        """Build inputs in declaration order, private to this recipe."""
        return Dependencies(self._graph, scope="build")

    @cached_property
    def dev_inputs(self) -> Dependencies:
        """Inputs enabled only for development tools."""
        return Dependencies(self._graph, scope="dev")

    def built_from(
        self, result: Package | Ref, source: Package | Ref, *, direct: bool = False
    ) -> bool:
        """Match a recorded build ancestor, optionally requiring a direct build edge."""
        return self._graph._built_from(
            result.ref if isinstance(result, Package) else result,
            source.ref if isinstance(source, Package) else source,
            direct=direct,
        )

    def require_pinned_inputs(self, *results: type[Package]) -> None:
        """Require direct build inputs for inherited pins of the specified formats."""
        schemas = {None if result is Package else result._schema()[0] for result in results}
        missing = [
            f"{pin.key} via {pin.source}"
            for pin in self._graph._inherited_pins()
            if pin.schema_id in schemas and pin.name not in self.build_inputs
        ]
        if missing:
            raise InvalidPackage(
                f"{self.ref} requires these pinned packages as direct build inputs: "
                + ", ".join(missing)
            )

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""
