"""Command line for the RTL team."""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Annotated

import typer
from vectra_rtl import BuildContext
from vectra_rtl import RtlTarget as TargetName
from vectra_rtl.cli import (
    ConfigOption,
    RtlTarget,
    add_init_rtl_project_command,
    add_slang_command,
    rtl_command,
    rtl_top_argument,
)
from vectra_rtl.recipes import RtlModelsRecipe

from vectra import timed
from vectra.api.errors import InvalidPackage
from vectra.tools.cli import (
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    recipe_command,
)

from ..common.cli import RecipePath, configure_team, team_app
from .checks import RtlChecks
from .policy import PHYSICAL_RTL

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
add_slang_command(
    app, context_factory=_build_context, resolver_option=("--exclude-macros", PHYSICAL_RTL)
)


@app.command()
def publish(ctx: typer.Context, path: RecipePath = _ROOT_RECIPE) -> None:
    """Publish the RTL, technology library or compiled memory recipe."""
    with recipe_command(ctx, path) as (catalog, recipe), timed("Publishing component package"):
        if not isinstance(recipe, RtlModelsRecipe):
            raise InvalidPackage(f"{path} must declare a component with RTL inputs")
        result = catalog.prepare(recipe).publish()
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
    with (
        rtl_command(ctx, path, build_context=_build_context(ctx), dev=physical) as context,
        timed("Running RTL lint"),
    ):
        report = RtlChecks(context).lint(
            module=top,
            physical=physical,
            target=target,
        )
        typer.echo(json.dumps(report))


@app.command()
def simulate(
    ctx: typer.Context,
    top: Annotated[
        str | None, rtl_top_argument(_build_context, require_declared_target=True)
    ] = None,
    *,
    path: RecipeOption = _ROOT_RECIPE,
    target: RtlTarget = TargetName.SIM,
) -> None:
    """Simulate one testbench or all declared or discovered testbenches."""
    with (
        rtl_command(ctx, path, build_context=_build_context(ctx)) as context,
        timed("Running RTL simulation"),
    ):
        report = RtlChecks(context).simulate(
            module=top, target=TargetName.SIM if target is None else target
        )
        typer.echo(json.dumps(report))
