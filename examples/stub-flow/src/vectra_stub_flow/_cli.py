"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast

import typer
import yaml  # type: ignore[import-untyped]

from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage

from .runtime import Stage, StageManifest, lint_stage, publish_stage

Manifest = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]


def team_app(help_text: str) -> typer.Typer:
    app = typer.Typer(no_args_is_help=True, help=help_text)

    @app.callback()
    def main(ctx: typer.Context, conan_home: Path | None = None) -> None:
        ctx.obj = conan_home

    return app


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, yaml.YAMLError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def downstream_app(help_text: str, stages: tuple[Stage, ...]) -> typer.Typer:
    app = team_app(help_text)
    by_name = {stage.result.stage: stage for stage in stages}
    for stage in stages:
        _register(app, stage)

    @app.command("lint")
    def lint(ctx: typer.Context, manifest: Manifest) -> None:
        """Check the inputs of a stage owned by this CLI."""
        with command_errors():
            document = StageManifest.read(manifest)
            if document.stage not in by_name:
                raise InvalidPackage(f"Stage {document.stage.value!r} is not available in this CLI")
            report = lint_stage(
                Catalog(cast(Path | None, ctx.obj)), document, by_name[document.stage]
            )
            typer.echo(json.dumps(report))

    return app


def _register(app: typer.Typer, stage: Stage) -> None:
    name = stage.result.stage

    @app.command(name.value, help=f"Run and publish {name.value}.")
    def run(ctx: typer.Context, manifest: Manifest) -> None:
        with command_errors():
            document = StageManifest.read(manifest)
            if document.stage is not name:
                raise InvalidPackage(f"Expected stage {name.value!r}, got {document.stage.value!r}")
            result = publish_stage(Catalog(cast(Path | None, ctx.obj)), document, stage)
            typer.echo(json.dumps(result.to_dict()))
