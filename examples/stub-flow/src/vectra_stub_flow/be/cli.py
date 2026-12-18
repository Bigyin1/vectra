"""Command line for the backend team."""

from __future__ import annotations

import typer

from ..common.cli import Publish, RecipePath, StageCommand, team_app
from ..hard_macro import Stage
from .stages import RouteStage, SynthesisStage

app = team_app("Run synthesis and physical implementation.")


@app.command(Stage.SYNTH.value)
def synth(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run synth."""
    StageCommand(ctx, path).run(SynthesisStage, publish=publish)


@app.command(Stage.ROUTE.value)
def route(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run route."""
    StageCommand(ctx, path).run(RouteStage, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a backend stage."""
    StageCommand(ctx, path).lint(SynthesisStage, RouteStage)
