"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from vectra.api.errors import CatalogError

RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]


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
    except (CatalogError, OSError, ValueError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
