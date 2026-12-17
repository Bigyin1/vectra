"""Resolve typed component results once per command, independently of publication."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, TypeVar

from .._internal.packages.graph import Graph
from .._internal.rtl.metadata import has_rtl_inputs
from .._internal.rtl.resolution.targets import macro_dependencies
from .config import VectraConfig
from .errors import InvalidPackage
from .outputs import StagePackage
from .recipes import ComponentRecipe, RtlRecipe
from .records import Record, Ref
from .rtl import BuildContext, RtlPackage, RtlTarget, SourceList, _prepared_sources, _testbenches
from .stages import MultiStageComponent, StagePins, StagePlan, stage_key

if TYPE_CHECKING:
    from .catalog import Catalog


PackageT = TypeVar("PackageT", bound=RtlPackage | StagePackage)


def _component(
    recipe: type[ComponentRecipe], ref: Ref, package_id: str, constraints: Mapping[str, str]
) -> MultiStageComponent:
    stages = recipe.stage_recipes()
    if not stages:
        raise InvalidPackage(f"Missing stage recipes for {ref}")
    names = {stage_key(item.stage): item for item in stages}
    primary = stage_key(stages[0].primary_stage)
    if len(names) != len(stages) or primary in names:
        raise InvalidPackage(f"Duplicate stage for {ref}")
    inputs = {}
    packages = {}
    graph = {}
    for key, stage in names.items():
        if not stage.inputs or stage.primary_stage != primary or stage.result.stage != key:
            raise InvalidPackage(f"Inconsistent primary or result for {key} of {ref}")
        groups = stage.input_types()
        inputs[key] = tuple(tuple(group) for group in groups)
        graph[key] = tuple(name for group in groups for name in group if name != primary)
        packages[key] = stage.package_name(ref.package_name, key)
    return MultiStageComponent(
        ref,
        package_id,
        stage_key(recipe.final_stage),
        packages,
        constraints,
        graph=graph,
        inputs=inputs,
        primary_stage=primary,
    )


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
    def _components(self) -> dict[Ref, ComponentRecipe]:
        graph = self._graph
        refs = dict.fromkeys(record.ref for record in graph.dependencies() if record.is_primary)
        if isinstance(self.primary, RtlRecipe) or (
            isinstance(self.primary, Ref) and has_rtl_inputs(graph.record)
        ):
            refs = {**dict.fromkeys(macro_dependencies(graph)), **refs}
        result = {}
        for ref in refs:
            recipe = graph.loaded_recipe(ref)
            if isinstance(recipe, ComponentRecipe):
                result[ref] = recipe
        return result

    @cached_property
    def stage_plan(self) -> StagePlan:
        """Use the working primary's lock or its published snapshot and inherited pins."""
        owner = self._graph.record if isinstance(self.primary, Ref) else self.primary
        constraints = owner.stage_constraints
        components = {
            ref.package_name: _component(
                type(recipe),
                ref,
                self._graph.package_id(ref),
                constraints.get(ref.package_name, {}),
            )
            for ref, recipe in self._components.items()
            if recipe.final_stage
        }
        if unknown := constraints.keys() - components.keys():
            raise InvalidPackage(f"Unknown component selections: {sorted(unknown)}")
        if isinstance(owner, ComponentRecipe):
            return StagePlan(components, owner.stage_lockfile)
        return StagePlan(components, inherited=self.inherited_stages, snapshot=owner.stage_lock)

    def dependencies(
        self, package_type: type[PackageT], *others: type[PackageT]
    ) -> tuple[PackageT, ...]:
        """Get only matching packages, using the same final history for every stage."""
        if RtlPackage in (package_type, *others):
            self._load_rtl()
        return tuple(
            self._package(ref, kind)
            for ref, recipe in self._components.items()
            for kind in (package_type, *others)
            if _provides(recipe, kind)
        )

    def _load_rtl(self) -> None:
        refs = tuple(
            ref
            for ref, recipe in self._components.items()
            if isinstance(recipe, RtlRecipe) and (ref, RtlPackage) not in self._packages
        )
        if refs:
            for record in self._graph.get_with_sources(refs):
                self._packages[record.ref, RtlPackage] = RtlPackage(record)

    def _package(self, ref: Ref, package_type: type[PackageT]) -> PackageT:
        key = ref, package_type
        package = self._packages.get(key)
        if isinstance(package, package_type):
            return package
        loaded = self._load(ref, package_type)
        self._packages[key] = loaded
        return loaded

    def _load(self, ref: Ref, package_type: type[PackageT]) -> PackageT:
        if issubclass(package_type, StagePackage):
            name = ref.package_name
            if name not in self.selected_stages:
                self.selected_stages[name] = self.stage_plan.resolve_component(self.catalog, name)
            record = self.selected_stages[name].result(self.catalog, stage_key(package_type.stage))
        else:
            record = self._graph.artifact(ref)
        return package_type(record)


def _provides(recipe: ComponentRecipe, package: type[PackageT]) -> bool:
    if issubclass(package, StagePackage):
        return any(stage.result is package for stage in recipe.stage_recipes())
    return isinstance(recipe, RtlRecipe) and (
        package is RtlPackage or getattr(package, "kind", None) == recipe.component_kind
    )


@dataclass(frozen=True)
class RtlContext(RecipeContext):
    """Inputs available to every tool in a working RTL project."""

    primary: RtlRecipe
    build_context: BuildContext = field(default_factory=BuildContext)
    config: VectraConfig = field(default_factory=VectraConfig)

    def sources(
        self, module: str | None = None, *, target: str | None, exclude_macros: bool = False
    ) -> SourceList:
        """Prepare the chosen target without resolving physical results."""
        return _prepared_sources(
            self.catalog,
            self.primary,
            module,
            target,
            context=self.build_context,
            exclude_macros=exclude_macros,
            config=self.config,
            graph=self._graph,
        )

    def testbench_sources(
        self, module: str | None = None, *, target: str = RtlTarget.SIM
    ) -> dict[str, SourceList]:
        """Select one or all local testbenches."""
        if target is None:
            raise InvalidPackage("Testbench target cannot be None. Omit target to use 'sim'.")
        return _testbenches(self.primary, self.sources(module, target=target))

    def publish(self) -> Record:
        """Publish the primary without running tools."""
        return self.primary.publish(self.catalog)
