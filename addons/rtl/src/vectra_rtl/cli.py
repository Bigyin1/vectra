"""Reusable commands and options for RTL tools."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.tools.common.context import catalog_for_context, command_errors
from vectra.tools.common.options import load_config_option
from vectra.tools.common.options import vectra_config as core_config

from . import BuildContext
from .config import RtlConfig
from .context import RtlContext
from .recipes import RtlRecipe
from .tools.completion import RtlTarget, RtlTop, rtl_top_argument
from .tools.init import RtlInitContext, add_init_rtl_project_command
from .tools.slang import add_slang_command


def _load_config(ctx: typer.Context, path: Path | None) -> Path | None:
    return load_config_option(ctx, path, RtlConfig)


ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        dir_okay=False,
        callback=_load_config,
        help="RTL settings file. Defaults to vectra.yaml in the working directory.",
    ),
]


def vectra_config(ctx: typer.Context) -> RtlConfig:
    config = core_config(ctx)
    if isinstance(config, RtlConfig):
        return config
    return RtlConfig.model_validate(config.model_dump())


def read_rtl_recipe(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


@contextmanager
def rtl_command(
    ctx: typer.Context, path: Path, *, build_context: BuildContext
) -> Iterator[RtlContext]:
    """Open one RTL tool invocation with the flow's options and error handling."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        yield catalog.context(
            read_rtl_recipe(catalog, path),
            expected=RtlContext,
            build_context=build_context,
            config=vectra_config(ctx),
        )


__all__ = [
    "ConfigOption",
    "RtlInitContext",
    "RtlTarget",
    "RtlTop",
    "add_init_rtl_project_command",
    "add_slang_command",
    "rtl_command",
    "rtl_top_argument",
    "vectra_config",
]
