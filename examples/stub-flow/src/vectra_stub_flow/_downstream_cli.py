"""Register the tool-stage commands shared by the DFT and backend CLIs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage

from ._cli import RecipePath, command_errors, team_app
from .packages import StageName
from .runtime import StageContext, lint_stage, publish_stage


def _stage_value(stage: str | None) -> str | None:
    return stage.value if isinstance(stage, StageName) else stage


def downstream_app(help_text: str, stages: tuple[type[StageContext], ...]) -> typer.Typer:
    app = team_app(help_text)
    by_name = {stage.result.stage.value: stage for stage in stages}
    for stage in stages:
        _register(app, stage)

    @app.command("lint")
    def lint(ctx: typer.Context, path: RecipePath) -> None:
        """Check the inputs of a stage owned by this CLI."""
        with command_errors():
            catalog = Catalog(cast(Path | None, ctx.obj))
            recipe = catalog.read_recipe(path)
            name = _stage_value(recipe.stage)
            if name is None or name not in by_name:
                raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
            metadata = lint_stage(catalog, recipe, by_name[name])
            typer.echo(json.dumps(metadata))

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
