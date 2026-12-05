"""Command line for the RTL team."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, cast

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe

from .._cli import RecipePath, command_errors, team_app
from . import checks, stage
from .context import RtlContext

app = team_app("Publish RTL, a technology library or compiled memory, or run developer checks.")
RtlVariant = Annotated[str | None, typer.Option(help="RTL variant from sources.yaml.")]
_ROOT_RECIPE = Path("conanfile.py")


@app.command()
def publish(ctx: typer.Context, path: RecipePath = _ROOT_RECIPE) -> None:
    """Publish the RTL, technology library or compiled memory recipe."""
    with command_errors():
        result = stage.publish(_rtl_context(ctx, path))
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context,
    path: RecipePath = _ROOT_RECIPE,
    *,
    physical: bool = False,
    module: str | None = None,
    variant: RtlVariant = None,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    with command_errors():
        report = checks.lint(
            _rtl_context(ctx, path),
            module=module,
            physical=physical,
            variant=variant,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    path: RecipePath = _ROOT_RECIPE,
    *,
    module: str | None = None,
    variant: RtlVariant = None,
) -> None:
    """Simulate one testbench or all declared testbenches."""
    with command_errors():
        report = checks.simulate(
            _rtl_context(ctx, path),
            module=module,
            variant=variant,
        )
        typer.echo(json.dumps(report))


def _rtl_context(ctx: typer.Context, path: Path) -> RtlContext:
    catalog = Catalog(cast(Path | None, ctx.obj))
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return RtlContext(catalog, recipe)
