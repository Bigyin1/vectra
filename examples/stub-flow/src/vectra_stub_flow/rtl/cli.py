"""Command line for the RTL team."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.tools.cli import (
    RtlTarget,
    RtlTestbenchArgument,
    RtlTopArgument,
    add_sources_command,
)

from .._cli import RecipePath, recipe_command, team_app
from . import checks, stage
from .context import RtlContext

app = team_app("Publish RTL, a technology library or compiled memory, or run developer checks.")
add_sources_command(app)
_ROOT_RECIPE = Path("conanfile.py")


@app.command()
def publish(ctx: typer.Context, path: RecipePath = _ROOT_RECIPE) -> None:
    """Publish the RTL, technology library or compiled memory recipe."""
    with _rtl_context(ctx, path) as context:
        result = stage.publish(context)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context,
    recipe_or_top: RtlTopArgument = None,
    top: RtlTopArgument = None,
    *,
    physical: bool = False,
    target: RtlTarget = None,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    path, selected_top = _recipe_and_top(recipe_or_top, top)
    with _rtl_context(ctx, path) as context:
        report = checks.lint(
            context,
            module=selected_top,
            physical=physical,
            target=target,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    recipe_or_top: RtlTestbenchArgument = None,
    top: RtlTestbenchArgument = None,
    *,
    target: RtlTarget = None,
) -> None:
    """Simulate one testbench or all declared testbenches."""
    path, selected_top = _recipe_and_top(recipe_or_top, top)
    with _rtl_context(ctx, path) as context:
        report = checks.simulate(
            context,
            module=selected_top,
            target=target,
        )
        typer.echo(json.dumps(report))


def _recipe_and_top(
    recipe_or_top: str | None, positional_top: str | None
) -> tuple[Path, str | None]:
    path = _ROOT_RECIPE
    if recipe_or_top is not None and Path(recipe_or_top).name == _ROOT_RECIPE.name:
        path = Path(recipe_or_top).expanduser()
        if not path.is_file():
            raise typer.BadParameter(f"Recipe file {path} does not exist.", param_hint="RECIPE")
    elif recipe_or_top is not None:
        if positional_top is not None:
            raise typer.BadParameter("Only one positional top is allowed.", param_hint="TOP")
        positional_top = recipe_or_top
    return path, positional_top


@contextmanager
def _rtl_context(ctx: typer.Context, path: Path) -> Iterator[RtlContext]:
    with recipe_command(ctx, path) as (catalog, recipe):
        if not isinstance(recipe, RtlRecipe):
            raise InvalidPackage(f"{path} must inherit from RtlRecipe")
        yield RtlContext(catalog, recipe)
