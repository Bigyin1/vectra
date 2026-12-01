"""Shared Typer plumbing for the team-owned command groups."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON

from .packages import StageName
from .runtime import StageContext, lint_stage, lock_stage, publish_stage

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


def _stage_value(stage: str | None) -> str | None:
    return stage.value if isinstance(stage, StageName) else stage


def downstream_app(help_text: str, stages: tuple[type[StageContext], ...]) -> typer.Typer:
    app = team_app(help_text)
    by_name = {stage.result.stage.value: stage for stage in stages}
    for stage in stages:
        _register(app, stage)

    def register_check(
        name: str,
        help_text: str,
        action: Callable[[Catalog, PackageRecipe, type[StageContext]], dict[str, JSON]],
    ) -> None:
        @app.command(name, help=help_text)
        def run(ctx: typer.Context, path: RecipePath) -> None:
            with command_errors():
                catalog = Catalog(cast(Path | None, ctx.obj))
                recipe = catalog.read_recipe(path)
                stage = _stage_value(recipe.stage)
                if stage is None or stage not in by_name:
                    raise InvalidPackage(f"Stage {stage!r} is not available in this CLI")
                typer.echo(json.dumps(action(catalog, recipe, by_name[stage])))

    register_check("lint", "Check the inputs of a stage owned by this CLI.", lint_stage)
    register_check(
        "lock",
        "Create or refresh this stage's conan.lock.",
        lambda catalog, recipe, stage: {"lockfile": str(lock_stage(catalog, recipe, stage))},
    )

    return app


def _register(app: typer.Typer, stage: type[StageContext]) -> None:
    name = stage.result.stage

    @app.command(name.value, help=f"Run and publish {name.value}.")
    def run(ctx: typer.Context, path: RecipePath) -> None:
        with command_errors():
            catalog = Catalog(cast(Path | None, ctx.obj))
            recipe = catalog.read_recipe(path)
            actual = _stage_value(recipe.stage)
            if actual != name.value:
                raise InvalidPackage(f"Expected stage {name.value!r}, got {actual!r}")
            result = publish_stage(catalog, recipe, stage)
            typer.echo(json.dumps(result.to_dict()))
