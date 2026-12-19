"""Resolve typed component results once per command, independently of publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from ..._internal.packages.graph import Graph
from ..._internal.stages import ComponentStages, StageLock, StagePins
from ..._internal.stages.component import stage_map
from ..._internal.stages.lock import merge_selections
from ..._internal.stages.selection import StagePlan
from ..errors import InvalidPackage
from ..recipes import ComponentRecipe
from ..records import Ref
from .components import Component, Components

if TYPE_CHECKING:
    from ..catalog import Catalog


@dataclass(frozen=True)
class RecipeContext:
    """Share one resolved primary graph across tools and stage lookups."""

    catalog: Catalog
    primary_ref: Ref
    _working_primary: ComponentRecipe | None = field(default=None, kw_only=True, repr=False)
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
    def _primary_recipe(self) -> ComponentRecipe | None:
        if self._working_primary is not None:
            return self._working_primary
        recipe = self._graph.loaded_recipe(self._graph.root_ref)
        return recipe if isinstance(recipe, ComponentRecipe) else None

    @cached_property
    def components(self) -> Components:
        """Dependencies of the owning primary, in graph order, keyed by package name."""
        graph = self._graph
        owner = type(self._primary_recipe) if self._primary_recipe is not None else ComponentRecipe
        result = {}
        roots = (item.ref for item in graph.dependencies())
        for record in graph.walk(roots, include=lambda item: item.is_primary):
            ref = record.ref
            recipe = graph.loaded_recipe(ref)
            if isinstance(recipe, ComponentRecipe):
                requests = owner.component_results.get(ref.package_name, {})
                requested = stage_map(requests, f"result for {ref.package_name}")
                result[ref.package_name] = Component(ref, self, recipe, requested)
        return Components(self, result)

    @cached_property
    def _stage_plan(self) -> StagePlan:
        """Use the working primary's lock or its published snapshot and inherited pins."""
        declared = (
            self._graph.record.component_results
            if self._working_primary is None
            else self._working_primary._requested_results()
        )
        results = {name: dict(stages) for name, stages in declared.items()}
        for item in self.components.topological(stop_at=_has_final):
            if _has_final(item):
                results.setdefault(item.ref.package_name, {}).setdefault(
                    item.final_stage.name, "latest"
                )
        components = {
            name: ComponentStages.from_recipe(
                type(item._recipe), item.ref, self._graph.package_id(item.ref), results[name]
            )
            for name, item in self.components.items()
            if name in results
        }
        if unknown := results.keys() - components.keys():
            raise InvalidPackage(f"Unknown component selections: {sorted(unknown)}")
        if self._working_primary is not None:
            return StagePlan(components, self._working_primary.stage_lockfile)
        owner = self._graph.record
        snapshot = owner._metadata.stage_lock
        if owner.is_editable and self._primary_recipe is not None:
            snapshot = StageLock._load_if_present(self._primary_recipe.stage_lockfile)
        inherited = merge_selections(owner._metadata.selected_stages, self._inherited_stages)
        return StagePlan(components, inherited=inherited, snapshot=snapshot)

    @cached_property
    def _resolved_stages(self) -> dict[str, StagePins]:
        return {}

    def _pins(self, name: str) -> StagePins:
        if name not in self._resolved_stages:
            self._resolved_stages[name] = self._stage_plan.resolve_component(self.catalog, name)
        return self._resolved_stages[name]


def _has_final(component: Component) -> bool:
    return component.final_stage is not component.primary_stage
