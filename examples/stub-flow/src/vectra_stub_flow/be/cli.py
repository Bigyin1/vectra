"""Command line for the backend team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from .stages import PnRRecipe, SynthesisRecipe

app = team_app("Run synthesis and physical implementation.")


@app.command()
def synth(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run synth."""
    StageCommand(ctx, path).run(SynthesisRecipe, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a backend stage."""
    StageCommand(ctx, path).lint(SynthesisRecipe, PnRRecipe)


@app.command()
def pnr(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run PnR with optional Scan Tcl."""
    StageCommand(ctx, path).run(PnRRecipe, publish=publish)
