"""Command line for the RTL team."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import BuildContext
from vectra.api.rtl import RtlTarget as TargetName
from vectra.tools.cli import (
    RecipeOption,
    RtlEdaVendor,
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
def publish(
    ctx: typer.Context, path: RecipePath = _ROOT_RECIPE, *, eda_vendor: RtlEdaVendor = None
) -> None:
    """Publish the RTL, technology library or compiled memory recipe."""
    with _rtl_context(ctx, path, eda_vendor) as context:
        result = stage.publish(context)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(  # noqa: PLR0913 - Each field is passed to Typer independently.
    ctx: typer.Context,
    top: RtlTopArgument = None,
    *,
    path: RecipeOption = _ROOT_RECIPE,
    physical: bool = False,
    target: RtlTarget = None,
    eda_vendor: RtlEdaVendor = None,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    with _rtl_context(ctx, path, eda_vendor) as context:
        report = checks.lint(
            context,
            module=top,
            physical=physical,
            target=target,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    top: RtlTestbenchArgument = None,
    *,
    path: RecipeOption = _ROOT_RECIPE,
    target: RtlTarget = TargetName.SIM,
    eda_vendor: RtlEdaVendor = None,
) -> None:
    """Simulate one testbench or all declared or discovered testbenches."""
    with _rtl_context(ctx, path, eda_vendor) as context:
        report = checks.simulate(
            context, module=top, target=TargetName.SIM if target is None else target
        )
        typer.echo(json.dumps(report))


@contextmanager
def _rtl_context(ctx: typer.Context, path: Path, eda_vendor: str | None) -> Iterator[RtlContext]:
    with recipe_command(ctx, path) as (catalog, recipe):
        if not isinstance(recipe, RtlRecipe):
            raise InvalidPackage(f"{path} must inherit from RtlRecipe")
        yield RtlContext(catalog, recipe, BuildContext(eda_vendor))
