"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, cast

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record
from vectra.api.runtime import StageContext, run_stage
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_lock_command,
    add_tree_command,
    create_workspace_app,
)

RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]
Publish = Annotated[bool, typer.Option("--publish", help="Publish the resulting Conan package.")]
workspace_app = create_workspace_app()


def configure_team(
    ctx: typer.Context,
    conan_home: Path | None = None,
    remote: str | None = None,
    _log_level: LogLevelOption = None,
    _log_file: LogFileOption = None,
    _config: ConfigOption = None,
) -> None:
    """Keep the catalog lazy so help and completion can run without Conan."""
    ctx.obj = partial(Catalog, conan_home, remote=remote)


def team_app(help_text: str, *, callback: Callable[..., None] = configure_team) -> typer.Typer:
    app = typer.Typer(no_args_is_help=True, help=help_text, callback=callback)
    add_lock_command(app)
    add_tree_command(app)
    return app


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


@contextmanager
def recipe_command(ctx: typer.Context, path: Path) -> Iterator[tuple[Catalog, PackageRecipe]]:
    """Load a recipe with the Conan home selected for this command."""
    with command_errors():
        catalog = cast(Callable[[], Catalog], ctx.obj)()
        yield catalog, catalog.read_recipe(path)


def execute_stage(
    ctx: typer.Context, path: Path, stage: type[StageContext], *, publish: bool
) -> None:
    """Run a tool stage using the command's selected recipe and Conan home."""
    with recipe_command(ctx, path) as (catalog, recipe):
        result = run_stage(catalog, recipe, stage, publish=publish)
        if isinstance(result, Record):
            typer.echo(json.dumps(result.to_dict()))
        else:
            outputs = {key.value: str(path) for key, path in result.items()}
            typer.echo(json.dumps({"stage": stage.result.stage, "outputs": outputs}))
