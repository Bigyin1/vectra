"""Command line for the RTL team."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import typer

from vectra.api.catalog import Catalog

from .._cli import RecipePath, command_errors, team_app
from . import stages

app = team_app("Publish RTL and check source lists.")


@app.command()
def publish(ctx: typer.Context, path: RecipePath) -> None:
    """Check and publish an RTL recipe and its SCM checkout."""
    with command_errors():
        catalog = Catalog(cast(Path | None, ctx.obj))
        result = stages.publish(catalog, stages.read_rtl(catalog, path))
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context, path: RecipePath, physical: bool = False, module: str | None = None
) -> None:
    """Check an RTL recipe with optional macro abstracts."""
    with command_errors():
        catalog = Catalog(cast(Path | None, ctx.obj))
        report = stages.lint(
            catalog,
            stages.read_rtl(catalog, path),
            module=module,
            physical=physical,
        )
        typer.echo(json.dumps(report))
