"""Command line for the backend team."""

from __future__ import annotations

import json

import typer

from .._cli import Publish, RecipePath, execute_stage, recipe_command, settings, team_app
from ..packages import StageName
from ..runtime import lint_stage
from .stages import RouteStage, SynthesisStage

app = team_app("Run synthesis and physical implementation.")


@app.command(StageName.SYNTH.value)
def synth(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run synth."""
    execute_stage(ctx, path, SynthesisStage, publish=publish)


@app.command(StageName.ROUTE.value)
def route(ctx: typer.Context, path: RecipePath, *, publish: Publish = False) -> None:
    """Run route."""
    execute_stage(ctx, path, RouteStage, publish=publish)


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a backend stage."""
    with recipe_command(ctx, path) as (catalog, recipe):
        metadata = lint_stage(catalog, recipe, SynthesisStage, RouteStage, settings=settings(ctx))
        typer.echo(json.dumps(metadata))
