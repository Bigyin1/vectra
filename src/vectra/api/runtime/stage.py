"""Bind flow-defined stages to locked recipe inputs and publish their outputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, overload

from frozendict import frozendict
from typing_extensions import Self

from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import upstream_history
from ..._internal.publication.inputs import PackageInput
from ..._internal.stages import StagePins
from ..errors import InvalidPackage
from ..recipes import StageRecipe
from ..records import JSON, Record, Ref
from ..rtl import BuildContext, RtlPackage, SourceList
from ..rtl.sources import _prepared_sources
from .context import RecipeContext
from .definition import InputPackage, Stage
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from .definition import StageResult


ResultT = TypeVar("ResultT", bound=InputPackage)
PackageT = TypeVar("PackageT")


class Upstream(frozendict[str, InputPackage]):
    """Direct inputs keyed by producer name, also accessible by their contract."""

    @overload
    def __getitem__(self, key: Stage[ResultT]) -> ResultT: ...

    @overload
    def __getitem__(self, key: str) -> InputPackage: ...

    def __getitem__(self, key: Stage | str) -> InputPackage:
        if isinstance(key, str):
            return super().__getitem__(key)
        package = super().__getitem__(key.name)
        key._check_result_type(type(package))
        return package

    def one(self, package_type: type[PackageT]) -> PackageT:
        """Get the input matching a declared parent type."""
        matches = [item for item in self.values() if isinstance(item, package_type)]
        if len(matches) != 1:
            raise InvalidPackage(
                f"Expected one upstream {package_type.__name__}, found {len(matches)}"
            )
        return matches[0]


@dataclass(frozen=True)
class _StageRun:
    """The recipe, graph and verified metadata captured before invoking a tool."""

    recipe: StageRecipe
    graph: Graph
    record: PackageInput
    lock: bytes | None


@dataclass(frozen=True)
class StageContext(RecipeContext):
    """Run a tool using the input and result types declared by its recipe."""

    definition: Stage = field(kw_only=True)
    primary: Ref
    upstream: Upstream
    private: Mapping[str, Record]
    lockfile: Path
    _run: _StageRun | None = field(default=None, kw_only=True, repr=False, compare=False)

    @cached_property
    def _graph(self) -> Graph:
        if self._run is None:
            return Graph(self.catalog, self.primary_ref, lockfile=self.lockfile)
        return self._run.graph.for_component(self.primary_ref)

    @property
    def primary_ref(self) -> Ref:
        return self.primary

    @classmethod
    def _from_recipe(cls, catalog: Catalog, recipe: StageRecipe) -> Self:
        """Resolve the declared upstream and private dependencies once, without running a tool."""
        lock = recipe.lockfile.read_bytes() if recipe.lockfile.is_file() else None
        graph = recipe._resolve(catalog)
        record = upstream_history(recipe._publication_input(), graph)
        dependencies = recipe._dependency_packages(graph)
        upstream = {
            name: _wrap(parent, dependencies[recipe.upstream_refs[name]], recipe.definition)
            for name, parent in recipe._parents.items()
        }
        roots = {
            package.primary_ref if isinstance(package, StagePackage) else package.ref
            for package in upstream.values()
        }
        if len(roots) != 1:
            raise InvalidPackage("Stage inputs must share one primary release")
        private = (dependencies[Ref(value)] for value in recipe.requires_packages)
        return cls(
            catalog,
            roots.pop(),
            Upstream(upstream),
            frozendict((item.ref.package_name, item) for item in private),
            recipe.lockfile,
            definition=recipe.definition,
            _run=_StageRun(recipe, graph, record, lock),
        )

    def publish(self, result: StageResult) -> Record:
        """Publish prepared files against the inputs resolved for this context."""
        from .execution import _publish_stage

        return _publish_stage(self, result)

    @property
    def _inherited_stages(self) -> Mapping[str, StagePins]:
        return self._run.record.selected_stages if self._run else {}

    def primary_sources(self, *, target: str, exclude_macros: bool = False) -> SourceList:
        """Read a direct RTL input using the same graph as its physical dependencies."""
        rtl = self.upstream.one(RtlPackage)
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
        package = parent._wrap(record)
        if consumer.check_input:
            consumer.check_input(package)
        return package
    if not record.is_primary:
        raise InvalidPackage(f"Expected primary input for {parent.name}, got {record.ref}")
    if issubclass(parent.result, RtlPackage):
        return parent.result(record)
    return record
