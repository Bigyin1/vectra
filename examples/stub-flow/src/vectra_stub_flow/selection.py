"""The stub flow uses Route as the physical handoff for a hard macro."""

from collections.abc import Mapping
from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import ComponentKind, Record, Ref
from vectra.api.rtl import MacroInput
from vectra.api.stages import MultiStageComponent, StagePins, StagePlan

from .packages import StageName, ToolPackage


def _stage_graph() -> dict[str, tuple[str, ...]]:
    # Reuse the same input declarations as the executable stages.
    from .be.stages import RouteStage, SynthesisStage
    from .dft.stages import DftInsertionStage, DftSimulationStage, ScanTclStage

    stages = (DftInsertionStage, SynthesisStage, ScanTclStage, RouteStage, DftSimulationStage)
    return {
        stage.result.stage.value: tuple(
            parent.stage.value for parent in stage.parents if issubclass(parent, ToolPackage)
        )
        for stage in stages
    }


def macro_plan(
    macros: Mapping[Ref, MacroInput],
    owner: RtlRecipe | Record,
    inherited: Mapping[str, StagePins] | None = None,
) -> StagePlan:
    components = {}
    for primary, item in macros.items():
        if item.kind is ComponentKind.COMPILED_MEMORY:
            continue  # Compiled memories already carry their own layout.
        packages = {
            stage.value: stage.ref(
                primary.namespace, primary.component, version=primary.version
            ).package_name
            for stage in StageName
            if stage != StageName.RTL
        }
        name = primary.package_name
        components[name] = MultiStageComponent(
            primary,
            item.package_id,
            StageName.ROUTE.value,
            packages,
            owner.stage_selection.get(name, {}),
            graph=_stage_graph(),
        )
    unknown = owner.stage_selection.keys() - components.keys()
    if unknown:
        raise InvalidPackage(f"Unknown macro selections: {sorted(unknown)}")
    if isinstance(owner, RtlRecipe):
        return StagePlan(components, owner.stage_lockfile)
    return StagePlan(components, inherited=inherited or {}, snapshot=owner.stage_lock)


def rtl_plan(_ctx: typer.Context, catalog: Catalog, path: Path) -> StagePlan:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return macro_plan(recipe.macro_inputs(catalog), recipe)
