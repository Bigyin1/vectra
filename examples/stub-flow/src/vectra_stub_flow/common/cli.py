"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import StageRecipe
from vectra.api.records import Record
from vectra.api.runtime import Stage, run_stage
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_lock_command,
    add_tree_command,
    create_workspace_app,
    recipe_command,
)

from .stage import StubContext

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


@dataclass(frozen=True)
class StageCommand:
    """The CLI invocation and recipe shared by local execution and inspection."""

    ctx: typer.Context
    path: Path

    def run(self, stage: Stage, *, publish: bool) -> None:
        with recipe_command(self.ctx, self.path) as (catalog, recipe):
            if not isinstance(recipe, StageRecipe) or recipe.definition is not stage:
                name = recipe.definition.name if isinstance(recipe, StageRecipe) else None
                raise InvalidPackage(f"Expected stage {stage.name!r}, got {name!r}")
            result = run_stage(catalog, recipe, publish=publish)
            if isinstance(result, Record):
                typer.echo(json.dumps(result.to_dict()))
            else:
                outputs = {key: str(path) for key, path in result.outputs.items()}
                typer.echo(json.dumps({"stage": stage.name, "outputs": outputs}))

    def lint(self, *stages: Stage) -> None:
        with recipe_command(self.ctx, self.path) as (catalog, recipe):
            name = recipe.definition.name if isinstance(recipe, StageRecipe) else None
            if not isinstance(recipe, StageRecipe) or recipe.definition not in stages:
                raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
            context = recipe.definition.create_context(catalog, recipe)
            if not isinstance(context, StubContext):
                raise InvalidPackage(f"Unexpected context for {name}")
            typer.echo(json.dumps(context.describe_inputs()))
