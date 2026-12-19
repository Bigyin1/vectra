"""Resolve typed component results once per command, independently of publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, TypeVar, cast

from ..._internal.packages.graph import Graph
from ..errors import InvalidPackage
from ..recipes import ComponentRecipe
from ..records import Ref
from ..rtl import RtlPackage
from ..stages import ComponentStages, StageLock, StagePins, StagePlan
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog


PackageT = TypeVar("PackageT", bound=RtlPackage | StagePackage)


@dataclass(frozen=True)
class RecipeContext:
    """Share one resolved primary graph across tools and stage lookups."""

    catalog: Catalog
    primary: ComponentRecipe | Ref
    selected_stages: dict[str, StagePins] = field(default_factory=dict, init=False)
    _packages: dict[tuple[Ref, type], RtlPackage | StagePackage] = field(
        default_factory=dict, init=False, repr=False
    )

    @cached_property
    def _graph(self) -> Graph:
        if isinstance(self.primary, Ref):
            return Graph(self.catalog, self.primary)
        return self.primary._resolve(self.catalog)

    @property
    def inherited_stages(self) -> Mapping[str, StagePins]:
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
    def stage_plan(self) -> StagePlan:
        """Use the working primary's lock or its published snapshot and inherited pins."""
        owner = self._graph.record if isinstance(self.primary, Ref) else self.primary
        constraints = owner.stage_constraints
        finals = owner.dependency_finals
        components = {
            ref.package_name: ComponentStages.from_recipe(
                type(recipe),
                ref,
                self._graph.package_id(ref),
                constraints.get(ref.package_name, {}),
                final=finals.get(ref.package_name),
            )
            for ref, recipe in self._components.items()
            if recipe.final_stages
        }
        if unknown := (constraints.keys() | finals.keys()) - components.keys():
            raise InvalidPackage(f"Unknown component selections: {sorted(unknown)}")
        if isinstance(owner, ComponentRecipe):
            return StagePlan(components, owner.stage_lockfile)
        snapshot = owner.stage_lock
        if owner.is_editable and self._primary_recipe is not None:
            snapshot = StageLock._load_if_present(self._primary_recipe.stage_lockfile)
        return StagePlan(components, inherited=self.inherited_stages, snapshot=snapshot)

    def dependencies(
        self, package_type: type[PackageT], *others: type[PackageT]
    ) -> tuple[PackageT, ...]:
        """Get only matching packages, using the same final history for every stage."""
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

    def _stage_result(self, ref: Ref, kind: type[StagePackage]) -> StagePackage:
        name = ref.package_name
        if name not in self.selected_stages:
            self.selected_stages[name] = self.stage_plan.resolve_component(self.catalog, name)
        pins = self.selected_stages[name]
        stage = self.stage_plan.components[name].producer(kind, pins)
        if not issubclass(stage.result, StagePackage):
            raise InvalidPackage(f"Invalid result for {stage.name}")
        cached = self._packages.get((ref, stage.result))
        if isinstance(cached, StagePackage):
            return cached
        package = stage.wrap(pins.result(self.catalog, stage.name))
        self._packages[ref, type(package)] = package
        return package
