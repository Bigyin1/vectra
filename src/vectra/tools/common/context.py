"""Lazy Conan access and consistent command failures for flow authors."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import typer

from ...api.catalog import Catalog
from ...api.errors import CatalogError, InvalidPackage
from ...api.recipes import PackageRecipe, RtlRecipe
from ...api.rtl import BuildContext
from ...api.runtime import RtlContext
from .options import vectra_config


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def catalog_for_context(ctx: typer.Context) -> Catalog:
    factory = Catalog if ctx.obj is None else cast(Callable[[], Catalog], ctx.obj)
    return factory()


def read_rtl_recipe(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


@contextmanager
def recipe_command(ctx: typer.Context, path: Path) -> Iterator[tuple[Catalog, PackageRecipe]]:
    """Load a recipe using the catalog selected by the flow."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        yield catalog, catalog.read_recipe(path)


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
