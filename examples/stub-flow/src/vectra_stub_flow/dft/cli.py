"""Command line for the DFT team."""

from __future__ import annotations

import json

import typer

from .._cli import RecipePath, recipe_command, team_app
from ..packages import StageName
from ..runtime import lint_stage, publish_stage
from .stages import DftInsertionStage, DftSimulationStage, ScanTclStage

app = team_app("Run DFT insertion, scan Tcl and vector simulation.")


@app.command(StageName.DFT_RTL.value)
def dft_rtl(ctx: typer.Context, path: RecipePath) -> None:
    """Run and publish dft-rtl."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = publish_stage(catalog, recipe, DftInsertionStage)
        typer.echo(json.dumps(result.to_dict()))


@app.command(StageName.SCAN_TCL.value)
def scan_tcl(ctx: typer.Context, path: RecipePath) -> None:
    """Run and publish scan-tcl."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = publish_stage(catalog, recipe, ScanTclStage)
        typer.echo(json.dumps(result.to_dict()))


@app.command(StageName.DFT_SIM.value)
def dft_sim(ctx: typer.Context, path: RecipePath) -> None:
    """Run and publish dft-sim."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = publish_stage(catalog, recipe, DftSimulationStage)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a DFT stage."""
    with recipe_command(ctx, path) as (catalog, recipe):
        metadata = lint_stage(catalog, recipe, DftInsertionStage, ScanTclStage, DftSimulationStage)
        typer.echo(json.dumps(metadata))
