"""Reusable commands and options for RTL tools."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.tools.cli import ConfigOption, vectra_config
from vectra.tools.common.context import catalog_for_context, command_errors

from . import BuildContext
from .context import RtlContext
from .recipes import RtlRecipe
from .tools.completion import RtlTarget, RtlTop, rtl_top_argument
from .tools.init import RtlInitContext, add_init_rtl_project_command
from .tools.slang import add_slang_command


def read_rtl_recipe(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


@contextmanager
def rtl_command(
    ctx: typer.Context, path: Path, *, build_context: BuildContext, dev: bool = False
) -> Iterator[RtlContext]:
    """Open one RTL tool invocation with the flow's options and error handling."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        yield catalog.prepare(
            read_rtl_recipe(catalog, path),
            expected=RtlContext,
            dev=dev,
            build_context=build_context,
            config=vectra_config(ctx),
        ).context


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
