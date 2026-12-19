"""Command line for the backend team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from .stages import PnR, Synthesis

app = team_app("Run synthesis and physical implementation.")


@app.command(Synthesis.name)
def synth(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run synth."""
    StageCommand(ctx, path).run(Synthesis, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a backend stage."""
    StageCommand(ctx, path).lint(Synthesis, PnR)


@app.command(PnR.name)
def pnr(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run PnR with optional Scan Tcl."""
    StageCommand(ctx, path).run(PnR, publish=publish)
