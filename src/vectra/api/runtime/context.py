"""Resolve typed component results once per command, independently of publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from ..._internal.packages.graph import Graph
from ..._internal.stages import ComponentStages, StageLock, StagePins
from ..._internal.stages.component import requested_results
from ..._internal.stages.lock import merge_selections
from ..._internal.stages.selection import StagePlan
from ..errors import InvalidPackage
from ..recipes import StageRecipe
from ..records import Ref
from .components import Components, Dependency

if TYPE_CHECKING:
    from ..catalog import Catalog


@dataclass(frozen=True)
class RecipeContext:
    """Share one resolved primary graph across tools and stage lookups."""

    catalog: Catalog
    primary_ref: Ref
    _working_primary: StageRecipe | None = field(default=None, kw_only=True, repr=False)
    _selected_stages: dict[str, StagePins] = field(default_factory=dict, init=False, repr=False)

    @cached_property
    def _graph(self) -> Graph:
        graph = self.catalog.resolve(self.primary_ref)
        if not graph.record.is_primary:
            raise InvalidPackage(f"Expected a primary package, got {self.primary_ref}")
        return graph

    @property
    def graph(self) -> Graph:
        """The resolved primary graph shared by tools in this invocation."""
        return self._graph

    @property
    def _inherited_stages(self) -> Mapping[str, StagePins]:
        return {}

    @cached_property
    def components(self) -> Components:
        """Dependencies of the owning primary, in graph order, keyed by package name."""
        graph = self._graph
        owner = self._working_primary or graph.loaded_recipe(graph.root_ref)
        declared = owner.component_results if isinstance(owner, StageRecipe) else {}
        result = {}
        roots = (item.ref for item in graph.dependencies())
        for record in graph.walk(roots, include=lambda item: item.is_primary):
            ref = record.ref
            recipe = graph.loaded_recipe(ref)
            if isinstance(recipe, StageRecipe) and recipe.is_primary:
                result[ref.package_name] = Dependency(
                    ref, self, recipe.component_type, tuple(declared.get(ref.package_name, {}))
                )
        return Components(self, result)

    def _component_requests(self) -> dict[str, ComponentStages]:
        """Add default final results only at the first multi-stage boundary."""
        declared = (
            self._graph.record.component_results
            if self._working_primary is None
            else requested_results(self._working_primary.component_results)
        )
        results = {name: dict(stages) for name, stages in declared.items()}
        for item in self.components.topological(stop_at=_has_final):
            if _has_final(item):
                results.setdefault(item.ref.package_name, {}).setdefault(
                    item.final_stage.name, "latest"
                )
        components = {
            name: ComponentStages.from_component(
                item._component_type, item.ref, self._graph.package_id(item.ref), results[name]
            )
            for name, item in self.components.items()
            if name in results
        }
        if unknown := results.keys() - components.keys():
            raise InvalidPackage(f"Unknown component selections: {sorted(unknown)}")
        return components

    @cached_property
    def _stage_plan(self) -> StagePlan:
        """Use the working primary's lock or its published snapshot and inherited pins."""
        components = self._component_requests()
        if self._working_primary is not None:
            return StagePlan(components, self._working_primary.stage_lockfile)
        owner = self._graph.record
        snapshot = owner._metadata.stage_lock
        if owner.is_editable:
            recipe = self._graph.loaded_recipe(owner.ref)
            if isinstance(recipe, StageRecipe) and recipe.is_primary:
                snapshot = StageLock._load_if_present(recipe.stage_lockfile)
        inherited = merge_selections(owner._metadata.selected_stages, self._inherited_stages)
        return StagePlan(components, inherited=inherited, snapshot=snapshot)


def _has_final(component: Dependency) -> bool:
    return component.final_stage is not component.primary_stage
