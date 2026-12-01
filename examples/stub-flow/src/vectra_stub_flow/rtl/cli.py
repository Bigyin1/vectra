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

app = team_app("Publish the RTL package or run developer checks.")
Targets = Annotated[list[str] | None, typer.Option("--target", help="Target. Repeat to combine.")]
_ROOT_RECIPE = Path("conanfile.py")


@app.command()
def publish(ctx: typer.Context, path: RecipePath = _ROOT_RECIPE) -> None:
    """Check and publish an RTL recipe and its SCM checkout."""
    with command_errors():
        catalog = Catalog(cast(Path | None, ctx.obj))
        result = stage.publish(catalog, _read_rtl(catalog, path))
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context,
    path: RecipePath = _ROOT_RECIPE,
    *,
    physical: bool = False,
    module: str | None = None,
    targets: Targets = None,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    with command_errors():
        catalog = Catalog(cast(Path | None, ctx.obj))
        report = checks.lint(
            catalog,
            _read_rtl(catalog, path),
            module=module,
            physical=physical,
            targets=targets or None,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    path: RecipePath = _ROOT_RECIPE,
    *,
    module: str | None = None,
    targets: Targets = None,
) -> None:
    """Simulate one testbench or all declared testbenches. The default target is SIM."""
    with command_errors():
        catalog = Catalog(cast(Path | None, ctx.obj))
        report = checks.simulate(
            catalog,
            _read_rtl(catalog, path),
            module=module,
            targets=targets or ("SIM",),
        )
        typer.echo(json.dumps(report))


def _read_rtl(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe
