"""Command line for the DFT team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from ..hard_macro import Stage
from .stages import DftInsertionStage, DftSimulationStage, ScanTclStage

app = team_app("Run DFT insertion, scan Tcl and vector simulation.")


@app.command(Stage.DFT_RTL.value)
def dft_rtl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-rtl."""
    StageCommand(ctx, path).run(DftInsertionStage, publish=publish)


@app.command(Stage.SCAN_TCL.value)
def scan_tcl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run scan-tcl."""
    StageCommand(ctx, path).run(ScanTclStage, publish=publish)


@app.command(Stage.DFT_SIM.value)
def dft_sim(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-sim."""
    StageCommand(ctx, path).run(DftSimulationStage, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a DFT stage."""
    StageCommand(ctx, path).lint(DftInsertionStage, ScanTclStage, DftSimulationStage)
