"""Command line for the DFT team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from .stages import DftInsertion, DftSimulation, ScanTcl

app = team_app("Run DFT insertion, scan Tcl and vector simulation.")


@app.command(DftInsertion.name)
def dft_rtl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-rtl."""
    StageCommand(ctx, path).run(DftInsertion, publish=publish)


@app.command(ScanTcl.name)
def scan_tcl(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run scan-tcl."""
    StageCommand(ctx, path).run(ScanTcl, publish=publish)


@app.command(DftSimulation.name)
def dft_sim(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run dft-sim."""
    StageCommand(ctx, path).run(DftSimulation, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a DFT stage."""
    StageCommand(ctx, path).lint(DftInsertion, ScanTcl, DftSimulation)
