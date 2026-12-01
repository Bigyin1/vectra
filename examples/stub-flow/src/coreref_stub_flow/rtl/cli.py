"""Command line for the RTL team."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import typer

from coreref.api.catalog import Catalog
from coreref.tools.manifest import ManifestFile

from .._cli import Manifest, command_errors, team_app
from . import stages

app = team_app("Publish RTL and check source lists.")


@app.command()
def publish(ctx: typer.Context, manifest: Manifest) -> None:
    """Check and publish an RTL manifest and its SCM checkout."""
    with command_errors():
        result = stages.publish(Catalog(cast(Path | None, ctx.obj)), ManifestFile(manifest))
        typer.echo(json.dumps(result.to_dict()))


@app.command()
def lint(
    ctx: typer.Context, manifest: Manifest, physical: bool = False, module: str | None = None
) -> None:
    """Check an RTL manifest with optional macro abstracts."""
    with command_errors():
        report = stages.lint(
            Catalog(cast(Path | None, ctx.obj)),
            ManifestFile(manifest),
            module=module,
            physical=physical,
        )
        typer.echo(json.dumps(report))
