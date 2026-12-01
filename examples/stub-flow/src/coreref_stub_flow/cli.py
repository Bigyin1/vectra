"""Each command runs one declared stage or checks its inputs."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast

import typer
import yaml  # type: ignore[import-untyped]

from coreref.api.catalog import Catalog
from coreref.api.errors import CatalogError, InvalidPackage
from coreref.tools.manifest import ManifestFile

from .stages import STAGES, StageManifest, lint, publish_rtl, publish_stage, read_manifest

app = typer.Typer(no_args_is_help=True)
Manifest = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]


@app.callback()
def main(ctx: typer.Context, conan_home: Path | None = None) -> None:
    """Run the CoreRef example route against a configured Conan registry."""
    ctx.obj = conan_home


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, yaml.YAMLError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


@app.command("rtl")
def rtl_command(ctx: typer.Context, manifest: Manifest) -> None:
    """Check and publish the RTL manifest and its SCM checkout."""
    with _command_errors():
        result = publish_rtl(Catalog(cast(Path | None, ctx.obj)), ManifestFile(manifest))
        typer.echo(json.dumps(result.to_dict()))


def _register(stage: str) -> None:
    @app.command(stage, help=f"Run and publish {stage}.")
    def run(ctx: typer.Context, manifest: Manifest) -> None:
        with _command_errors():
            document = StageManifest.model_validate(read_manifest(manifest))
            if document.stage != stage:
                raise InvalidPackage(f"Expected stage {stage!r}, got {document.stage!r}")
            result = publish_stage(Catalog(cast(Path | None, ctx.obj)), document)
            typer.echo(json.dumps(result.to_dict()))


for name in STAGES:
    _register(name)


@app.command("lint")
def lint_command(
    ctx: typer.Context, manifest: Manifest, physical: bool = False, module: str | None = None
) -> None:
    """Check inputs using an existing stage manifest."""
    with _command_errors():
        report = lint(
            Catalog(cast(Path | None, ctx.obj)), manifest, module=module, physical=physical
        )
        typer.echo(json.dumps(report))


if __name__ == "__main__":
    app()
