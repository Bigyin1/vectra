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

from .hard_macro import Stage, ToolRecipe
from .packages import ToolPackage
from .runtime import StageContext


def _stage_graph() -> dict[str, tuple[str, ...]]:
    # Reuse the same input declarations as the executable stages.
    from .be.stages import RouteStage, SynthesisStage
    from .dft.stages import DftInsertionStage, DftSimulationStage, ScanTclStage

    stages: tuple[type[StageContext], ...] = (
        DftInsertionStage,
        SynthesisStage,
        ScanTclStage,
        RouteStage,
        DftSimulationStage,
    )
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
            stage.value: ToolRecipe.package_name(primary.package_name, stage)
            for stage in Stage
            if stage != Stage.RTL
        }
        name = primary.package_name
        components[name] = MultiStageComponent(
            primary,
            item.package_id,
            Stage.ROUTE.value,
            packages,
            owner.stage_constraints.get(name, {}),
            graph=_stage_graph(),
        )
    unknown = owner.stage_constraints.keys() - components.keys()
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
