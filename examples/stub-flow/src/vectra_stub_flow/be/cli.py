"""Command line for the backend team."""

from __future__ import annotations

import json

import typer

from .._cli import RecipePath, recipe_command, team_app
from ..packages import StageName
from ..runtime import lint_stage, publish_stage
from .stages import RouteStage, SynthesisStage

app = team_app("Run synthesis and physical implementation.")


@app.command(StageName.SYNTH.value)
def synth(ctx: typer.Context, path: RecipePath) -> None:
    """Run and publish synth."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = publish_stage(catalog, recipe, SynthesisStage)
        typer.echo(json.dumps(result.to_dict()))


@app.command(StageName.ROUTE.value)
def route(ctx: typer.Context, path: RecipePath) -> None:
    """Run and publish route."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = publish_stage(catalog, recipe, RouteStage)
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(ctx: typer.Context, path: RecipePath) -> None:
    """Check the inputs of a backend stage."""
    with recipe_command(ctx, path) as (catalog, recipe):
        metadata = lint_stage(catalog, recipe, SynthesisStage, RouteStage)
        typer.echo(json.dumps(metadata))
