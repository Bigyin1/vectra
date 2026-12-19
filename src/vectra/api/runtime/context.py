"""Resolve typed component results once per command, independently of publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, TypeVar, cast

from ..._internal.packages.graph import Graph
from ..._internal.stages import ComponentStages, StageLock, StagePins
from ..._internal.stages.component import stage_key
from ..._internal.stages.selection import StagePlan
from ..errors import InvalidPackage
from ..recipes import ComponentRecipe
from ..records import Ref
from ..rtl import RtlPackage
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from .definition import Stage


PackageT = TypeVar("PackageT", bound=RtlPackage | StagePackage)


@dataclass(frozen=True)
class RecipeContext:
    """Share one resolved primary graph across tools and stage lookups."""

    catalog: Catalog
    primary: ComponentRecipe | Ref
    _selected_stages: dict[str, StagePins] = field(default_factory=dict, init=False, repr=False)
    _results: dict[tuple[str, str], StagePackage] = field(
        default_factory=dict, init=False, repr=False
    )
    _packages: dict[tuple[Ref, type], RtlPackage | StagePackage] = field(
        default_factory=dict, init=False, repr=False
    )

    @cached_property
    def _graph(self) -> Graph:
        if isinstance(self.primary, Ref):
            return Graph(self.catalog, self.primary)
        return self.primary._resolve(self.catalog)

    @property
    def _inherited_stages(self) -> Mapping[str, StagePins]:
        return {}

    @cached_property
    def _primary_recipe(self) -> ComponentRecipe | None:
        if isinstance(self.primary, ComponentRecipe):
            return self.primary
        recipe = self._graph.loaded_recipe(self._graph.root_ref)
        return recipe if isinstance(recipe, ComponentRecipe) else None

    @cached_property
    def _components(self) -> dict[Ref, ComponentRecipe]:
        graph = self._graph
        owner = type(self._primary_recipe) if self._primary_recipe is not None else ComponentRecipe
        result = {}
        for ref in owner._component_refs(graph):
            recipe = graph.loaded_recipe(ref)
            if isinstance(recipe, ComponentRecipe):
                result[ref] = recipe
        return result

    @cached_property
    def _stage_plan(self) -> StagePlan:
        """Use the working primary's lock or its published snapshot and inherited pins."""
        results = (
            self._graph.record.component_results
            if isinstance(self.primary, Ref)
            else self.primary._requested_results()
        )
        components = {
            ref.package_name: ComponentStages.from_recipe(
                type(recipe), ref, self._graph.package_id(ref), results[ref.package_name]
            )
            for ref, recipe in self._components.items()
            if ref.package_name in results
        }
        if unknown := results.keys() - components.keys():
            raise InvalidPackage(f"Unknown component selections: {sorted(unknown)}")
        if not isinstance(self.primary, Ref):
            return StagePlan(components, self.primary.stage_lockfile)
        owner = self._graph.record
        snapshot = owner._metadata.stage_lock
        if owner.is_editable and self._primary_recipe is not None:
            snapshot = StageLock._load_if_present(self._primary_recipe.stage_lockfile)
        return StagePlan(components, inherited=self._inherited_stages, snapshot=snapshot)

    def dependencies(
        self, package_type: type[PackageT], *others: type[PackageT]
    ) -> tuple[PackageT, ...]:
        """Get only matching packages, using the same selection for every stage."""
        matches = []
        missing: dict[type[PackageT], list[Ref]] = {}
        for ref, recipe in self._components.items():
            for kind in (package_type, *others):
                if not kind._matches(recipe):
                    continue
                matches.append((ref, kind))
                if (ref, kind) not in self._packages:
                    missing.setdefault(kind, []).append(ref)
        for kind, refs in missing.items():
            self._load(kind, tuple(refs))
        # Each entry is an instance of the requested type or a concrete subtype.
        packages = (cast(PackageT, self._packages[key]) for key in matches)
        return tuple({(item.ref, type(item)): item for item in packages}.values())

    def _load(self, kind: type[PackageT], refs: tuple[Ref, ...]) -> None:
        if issubclass(kind, StagePackage):
            for ref in refs:
                self._packages[ref, kind] = self._stage_result(ref, kind)
        else:
            for record in kind._records(self._graph, refs):
                self._packages[record.ref, kind] = kind(record)

    def _pins(self, name: str) -> StagePins:
        return self._selected_stages.get(name) or self._stage_plan.resolve_component(
            self.catalog, name
        )

    def result(self, component: str, stage: Stage | str) -> StagePackage:
        """Read a named result or predecessor from the same history used by dependencies()."""
        name = stage_key(stage)
        request = self._stage_plan.request(component)
        producer = request.definitions.get(name)
        if producer is None:
            raise InvalidPackage(f"Unknown stage {name!r} for {component}")
        return self._load_result(component, producer, self._pins(component))

    def _stage_result(self, ref: Ref, kind: type[StagePackage]) -> StagePackage:
        name = ref.package_name
        pins = self._pins(name)
        stage = self._stage_plan.components[name].producer(kind, pins)
        return self._load_result(name, stage, pins)

    def _load_result(self, name: str, stage: Stage, pins: StagePins) -> StagePackage:
        key = name, stage.name
        if key not in self._results:
            self._results[key] = stage._wrap(pins.result(self.catalog, stage.name))
            self._selected_stages[name] = pins
        return self._results[key]
