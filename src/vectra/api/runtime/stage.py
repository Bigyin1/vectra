"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, TypeVar

from typing_extensions import Self

from ..._internal.packages.graph import Graph
from ..errors import InvalidPackage
from ..recipes import StageRecipe
from ..records import JSON, Record, Ref
from ..rtl import BuildContext, RtlPackage, SourceList
from ..rtl.sources import _prepared_sources
from ..stages import StagePins
from ..stages.lock import merge_pins
from .context import RecipeContext
from .definition import Stage
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog


InputPackage: TypeAlias = Record | RtlPackage | StagePackage
PackageT = TypeVar("PackageT")


@dataclass(frozen=True)
class StageContext(RecipeContext):
    """Run a tool using the input and result types declared by its recipe."""

    definition: Stage = field(kw_only=True)
    primary: Ref
    upstream: Mapping[str, InputPackage]
    stage_dependencies: tuple[Record, ...]
    lockfile: Path
    _stage_graph: Graph | None = field(default=None, kw_only=True, repr=False, compare=False)

    @cached_property
    def _graph(self) -> Graph:
        if self._stage_graph is None:
            return Graph(self.catalog, self.primary_ref, lockfile=self.lockfile)
        return self._stage_graph.for_component(self.primary_ref)

    @property
    def primary_ref(self) -> Ref:
        return self.primary

    @classmethod
    def from_recipe(cls, catalog: Catalog, recipe: StageRecipe) -> Self:
        """Resolve the declared upstream and private dependencies once, without running a tool."""
        if cls is not recipe.definition.context:
            raise InvalidPackage(f"Expected context {recipe.definition.context.__name__}")
        parents = recipe.bind_inputs(recipe.upstream_refs)
        graph = recipe._resolve(catalog)
        dependencies = recipe._dependency_packages(graph)
        upstream = {
            name: _wrap(parent, dependencies[recipe.upstream_refs[name]], recipe.definition)
            for name, parent in parents.items()
        }
        roots = {
            package.primary_ref if isinstance(package, StagePackage) else package.ref
            for package in upstream.values()
        }
        if len(roots) != 1:
            raise InvalidPackage("Stage inputs must share one primary release")
        private = tuple(dependencies[Ref(value)] for value in recipe.requires_packages)
        return cls(
            catalog,
            roots.pop(),
            upstream,
            private,
            recipe.lockfile,
            definition=recipe.definition,
            _stage_graph=graph,
        )

    def input(self, package_type: type[PackageT]) -> PackageT:
        """Get the input matching a declared parent type."""
        matches = [item for item in self.upstream.values() if isinstance(item, package_type)]
        if len(matches) != 1:
            raise InvalidPackage(
                f"Expected one upstream {package_type.__name__}, found {len(matches)}"
            )
        return matches[0]

    @property
    def inherited_stages(self) -> Mapping[str, StagePins]:
        """Merge implementation choices already fixed by the upstream stages."""
        inherited: dict[str, StagePins] = {}
        for package in self.upstream.values():
            if isinstance(package, StagePackage):
                inherited = merge_pins(inherited, package.selected_stages)
        return inherited

    def primary_sources(self, *, target: str, exclude_macros: bool = False) -> SourceList:
        """Read a direct RTL input using the same graph as its physical dependencies."""
        rtl = self.input(RtlPackage)
        return _prepared_sources(
            self.catalog,
            rtl.ref,
            None,
            target,
            context=BuildContext(),
            config=None,
            exclude_macros=exclude_macros,
            graph=self._graph,
        )

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}


def _wrap(parent: Stage, record: Record, consumer: Stage) -> InputPackage:
    if issubclass(parent.result, StagePackage):
        package = parent.wrap(record)
        if consumer.check_input:
            consumer.check_input(package)
        return package
    if not record.is_primary:
        raise InvalidPackage(f"Expected primary input for {parent.name}, got {record.ref}")
    if issubclass(parent.result, RtlPackage):
        return parent.result(record)
    return record
