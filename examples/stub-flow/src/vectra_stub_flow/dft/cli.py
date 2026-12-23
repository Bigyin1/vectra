"""Command line for the DFT team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from .stages import DftInsertionRecipe, DftSimulationRecipe, ScanTclRecipe

app = team_app("Run DFT insertion, scan Tcl and vector simulation.")


@app.command()
def dft_rtl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-rtl."""
    StageCommand(ctx, path).run(DftInsertionRecipe, publish=publish)


@app.command()
def scan_tcl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run scan-tcl."""
    StageCommand(ctx, path).run(ScanTclRecipe, publish=publish)


@app.command()
def dft_sim(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-sim."""
    StageCommand(ctx, path).run(DftSimulationRecipe, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a DFT stage."""
    StageCommand(ctx, path).lint(DftInsertionRecipe, ScanTclRecipe, DftSimulationRecipe)
