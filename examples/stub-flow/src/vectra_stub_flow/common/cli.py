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
from vectra.tools.cli import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    add_lock_command,
    add_tree_command,
    create_workspace_app,
    recipe_command,
)

from .reports import describe_inputs
from .stage import GeneratedRecipe, StubContext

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

    def run(self, expected: type[GeneratedRecipe], *, publish: bool) -> None:
        with recipe_command(self.ctx, self.path) as (catalog, recipe):
            if not isinstance(recipe, expected):
                name = getattr(recipe.context_type, "command", None)
                raise InvalidPackage(
                    f"Expected stage {expected.context_type.command!r}, got {name!r}"
                )
            execution = catalog.prepare(recipe, expected=StubContext)
            if publish:
                typer.echo(json.dumps(execution.run_and_publish().to_dict()))
            else:
                result = execution.run()
                outputs = {key: str(path) for key, path in result.outputs.items()}
                typer.echo(json.dumps({"stage": expected.context_type.command, "outputs": outputs}))

    def lint(self, *recipes: type[GeneratedRecipe]) -> None:
        with recipe_command(self.ctx, self.path) as (catalog, recipe):
            if not isinstance(recipe, recipes):
                name = getattr(recipe.context_type, "command", None)
                raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
            context = catalog.prepare(recipe, expected=StubContext).context
            typer.echo(json.dumps(describe_inputs(context)))
