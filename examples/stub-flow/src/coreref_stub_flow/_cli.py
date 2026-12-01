"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast

import typer
import yaml  # type: ignore[import-untyped]

from coreref.api.catalog import Catalog
from coreref.api.errors import CatalogError, InvalidPackage

from .runtime import Stage, StageManifest, lint_stage, publish_stage, read_manifest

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


def downstream_app(help_text: str, stages: Mapping[str, Stage]) -> typer.Typer:
    app = team_app(help_text)
    for name, stage in stages.items():
        _register(app, name, stage)

    @app.command("lint")
    def lint(ctx: typer.Context, manifest: Manifest) -> None:
        """Check the inputs of a stage owned by this CLI."""
        with command_errors():
            data = read_manifest(manifest)
            name = data.get("stage") if isinstance(data, Mapping) else None
            if not isinstance(name, str) or name not in stages:
                raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
            document = StageManifest.model_validate(data)
            report = lint_stage(Catalog(cast(Path | None, ctx.obj)), document, stages[name])
            typer.echo(json.dumps(report))

    return app


def _register(app: typer.Typer, name: str, stage: Stage) -> None:
    @app.command(name, help=f"Run and publish {name}.")
    def run(ctx: typer.Context, manifest: Manifest) -> None:
        with command_errors():
            document = StageManifest.model_validate(read_manifest(manifest))
            if document.stage != name:
                raise InvalidPackage(f"Expected stage {name!r}, got {document.stage!r}")
            result = publish_stage(Catalog(cast(Path | None, ctx.obj)), document, stage)
            typer.echo(json.dumps(result.to_dict()))
