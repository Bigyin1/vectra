"""Command line for the DFT team."""

from __future__ import annotations

import json

import typer

from .._cli import Publish, RecipePath, execute_stage, recipe_command, team_app
from ..packages import StageName
from ..runtime import lint_stage
from .stages import DftInsertionStage, DftSimulationStage, ScanTclStage

app = team_app("Run DFT insertion, scan Tcl and vector simulation.")


@app.command(StageName.DFT_RTL.value)
def dft_rtl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-rtl."""
    execute_stage(ctx, path, DftInsertionStage, publish=publish)


@app.command(StageName.SCAN_TCL.value)
def scan_tcl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run scan-tcl."""
    execute_stage(ctx, path, ScanTclStage, publish=publish)


@app.command(StageName.DFT_SIM.value)
def dft_sim(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-sim."""
    execute_stage(ctx, path, DftSimulationStage, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a DFT stage."""
    with recipe_command(ctx, path) as (catalog, recipe):
        metadata = lint_stage(catalog, recipe, DftInsertionStage, ScanTclStage, DftSimulationStage)
        typer.echo(json.dumps(metadata))
