"""Command line for the RTL team."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.tools.cli import add_sources_command

from .._cli import RecipePath, recipe_command, team_app
from . import checks, stage
from .context import RtlContext

app = team_app("Publish RTL, a technology library or compiled memory, or run developer checks.")
add_sources_command(app, macro_views=checks.macro_views)
RtlTarget = Annotated[str | None, typer.Option(help="RTL target from sources.yaml.")]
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
    path: RecipePath = _ROOT_RECIPE,
    *,
    physical: bool = False,
    module: str | None = None,
    target: RtlTarget = None,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    with _rtl_context(ctx, path) as context:
        report = checks.lint(
            context,
            module=module,
            physical=physical,
            target=target,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    path: RecipePath = _ROOT_RECIPE,
    *,
    module: str | None = None,
    target: RtlTarget = None,
) -> None:
    """Simulate one testbench or all declared testbenches."""
    with _rtl_context(ctx, path) as context:
        report = checks.simulate(
            context,
            module=module,
            target=target,
        )
        typer.echo(json.dumps(report))


@contextmanager
def _rtl_context(ctx: typer.Context, path: Path) -> Iterator[RtlContext]:
    with recipe_command(ctx, path) as (catalog, recipe):
        if not isinstance(recipe, RtlRecipe):
            raise InvalidPackage(f"{path} must inherit from RtlRecipe")
        yield RtlContext(catalog, recipe)
