"""The stub flow uses Route as the physical handoff for a hard macro."""

from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.runtime import RtlContext
from vectra.api.stages import StagePlan


def rtl_plan(_ctx: typer.Context, catalog: Catalog, path: Path) -> StagePlan:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return RtlContext(catalog, recipe).stage_plan
