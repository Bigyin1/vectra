"""The stub flow uses Route as the physical handoff for a hard macro."""

from collections.abc import Mapping
from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.stages import StagePins, StagePlan, StageRequest
from vectra.tools.cli import stage_lock_path, vectra_config

from .packages import StageName


def macro_plan(
    macros: Mapping[Ref, str],
    config: VectraConfig,
    path: Path,
    inherited: Mapping[str, StagePins] | None = None,
) -> StagePlan:
    requests = {}
    for primary, package_id in macros.items():
        if primary.team is not None:
            continue  # Compiled memories already carry their own layout.
        packages = {
            stage.value: stage.ref(
                primary.namespace, primary.component, version=primary.version
            ).package_name
            for stage in StageName
            if stage != StageName.RTL
        }
        name = primary.package_name
        requests[name] = StageRequest(
            primary,
            package_id,
            StageName.ROUTE.value,
            packages,
            config.stage_selection.get(name, {}),
        )
    unknown = config.stage_selection.keys() - requests.keys()
    if unknown:
        raise InvalidPackage(f"Unknown macro selections: {sorted(unknown)}")
    return StagePlan(requests, path, inherited or {})


def rtl_plan(ctx: typer.Context, catalog: Catalog, path: Path) -> StagePlan:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return macro_plan(recipe.macro_inputs(catalog), vectra_config(ctx), stage_lock_path(ctx))
