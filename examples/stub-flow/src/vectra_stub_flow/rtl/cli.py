"""Command line for the RTL team."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Annotated

import typer

from vectra import timed
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.rtl import BuildContext
from vectra.api.rtl import RtlTarget as TargetName
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    RtlTarget,
    add_init_rtl_project_command,
    add_slang_command,
    add_stage_commands,
    rtl_top_argument,
    stage_lock_path,
    vectra_config,
)

from .._cli import RecipePath, configure_team, recipe_command, team_app
from ..selection import rtl_plan
from . import checks, stage
from .context import RtlContext

_ROOT_RECIPE = Path("conanfile.py")


class EdaVendor(str, Enum):
    """Tool vendors supported by the stub flow."""

    CADENCE = "cadence"
    SYNOPSYS = "synopsys"


def _configure_rtl(
    ctx: typer.Context,
    conan_home: Path | None = None,
    remote: str | None = None,
    _log_level: LogLevelOption = None,
    _log_file: LogFileOption = None,
    _config: ConfigOption = None,
    _eda_vendor: Annotated[
        EdaVendor | None,
        typer.Option("--eda-vendor", help="Select an EDA vendor for File Set selectors."),
    ] = None,
) -> None:
    configure_team(ctx, conan_home, remote)


def _build_context(ctx: typer.Context) -> BuildContext:
    vendor = ctx.parent.params.get("_eda_vendor") if ctx.parent is not None else None
    if isinstance(vendor, str):
        return BuildContext(eda_vendor=vendor)
    return BuildContext()


RtlTop = Annotated[str | None, rtl_top_argument(_build_context)]
app = team_app(
    "Publish RTL, a technology library or compiled memory, or run developer checks.",
    callback=_configure_rtl,
)
add_init_rtl_project_command(app)
add_stage_commands(app, plan_factory=rtl_plan)
add_slang_command(app, context_factory=_build_context)


@app.command()
def publish(ctx: typer.Context, path: RecipePath = _ROOT_RECIPE) -> None:
    """Publish the RTL, technology library or compiled memory recipe."""
    with _rtl_context(ctx, path) as context, timed("Publishing component package"):
        result = stage.publish(context)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context,
    top: RtlTop = None,
    *,
    path: RecipeOption = _ROOT_RECIPE,
    physical: bool = False,
    target: RtlTarget = TargetName.LINT,
) -> None:
    """Lint a module or the recipe top with optional macro abstracts."""
    with _rtl_context(ctx, path) as context, timed("Running RTL lint"):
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
    top: RtlTop = None,
    *,
    path: RecipeOption = _ROOT_RECIPE,
    target: RtlTarget = TargetName.SIM,
) -> None:
    """Simulate one testbench or all declared or discovered testbenches."""
    with _rtl_context(ctx, path) as context, timed("Running RTL simulation"):
        report = checks.simulate(
            context, module=top, target=TargetName.SIM if target is None else target
        )
        typer.echo(json.dumps(report))


@contextmanager
def _rtl_context(ctx: typer.Context, path: Path) -> Iterator[RtlContext]:
    with recipe_command(ctx, path) as (catalog, recipe):
        if not isinstance(recipe, RtlRecipe):
            raise InvalidPackage(f"{path} must inherit from RtlRecipe")
        yield RtlContext(
            catalog, recipe, _build_context(ctx), vectra_config(ctx), stage_lock_path(ctx)
        )
