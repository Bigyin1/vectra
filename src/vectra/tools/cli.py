"""Typer commands for Vectra."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel, ConfigDict
from rich.console import Console

from .._internal.conan.lockfile import create_lockfile
from .._internal.errors import InvalidPackage
from .._internal.packages.catalog import Catalog
from .._internal.rtl.inputs import BuildContext, source_list
from ..api import RtlRecipe
from ._completion import RtlTarget, RtlTop, _empty_build_context
from ._init import RtlInitContext, initialize_project
from ._options import (
    ConfigOption,
    DevOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    catalog_for_context,
    command_errors,
    vectra_config,
)
from ._tree import dependency_tree
from ._workspace import create_workspace_app

_RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]
_ExcludeMacros = Annotated[
    bool, typer.Option("--exclude-macros", help="Leave out hard macro RTL models.")
]


def add_init_rtl_project_command(
    app: typer.Typer,
    *,
    name: str = "init",
    post_init: Callable[[RtlInitContext], None] | None = None,
) -> None:
    """Register RTL initialization without requiring a Conan profile.

    Run post_init after the standard files are ready, including on repeat runs.
    Use created_files to customize new templates without overwriting user edits.
    """

    @app.command(name)
    def init_rtl_project(
        package: Annotated[
            str | None,
            typer.Argument(help="namespace.component[.rtl] (default local.<directory>)."),
        ] = None,
        *,
        version: Annotated[str, typer.Option(help="Initial Conan version.")] = "0.1.0",
        project_dir: Annotated[
            Path, typer.Option(file_okay=False, help="RTL project directory.")
        ] = Path("."),
    ) -> None:
        """Create an RTL recipe, source manifest and project settings."""
        with command_errors():
            project = initialize_project(project_dir.resolve(), package, version)
            if post_init is not None:
                post_init(project)
            typer.echo("Next, review the files and run vectra lock in the project directory.")


def add_lock_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``lock`` with the flow's catalog and native Conan lockfile format."""

    @app.command()
    def lock(
        ctx: typer.Context,
        path: _RecipePath = Path("conanfile.py"),
        *,
        update: Annotated[
            bool, typer.Option("--update", help="Check the remote for revisions.")
        ] = False,
    ) -> None:
        """Create or refresh conan.lock next to the recipe."""
        with command_errors():
            catalog = catalog_factory(ctx)
            typer.echo(create_lockfile(catalog._client, path.resolve(), update=update))


def _rtl_recipe(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


class _SlangOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    args: tuple[str, ...] = ()


def add_slang_command(
    app: typer.Typer,
    *,
    catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context,
    context_factory: Callable[[typer.Context], BuildContext] = _empty_build_context,
) -> None:
    """Register the optional Slang check."""

    @app.command()
    def slang(  # noqa: PLR0913 - CLI options.
        ctx: typer.Context,
        top: RtlTop = None,
        *,
        path: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = None,
        exclude_macros: _ExcludeMacros = False,
        dev: DevOption = False,
    ) -> None:
        """Run slang on the selected RTL without blackbox models."""
        with command_errors():
            from .._internal.rtl.slang import run_slang

            config = vectra_config(ctx)
            options = _SlangOptions.model_validate((config.model_extra or {}).get("slang", {}))
            catalog = catalog_factory(ctx)
            inputs = source_list(
                catalog,
                _rtl_recipe(catalog, path),
                top,
                target=target,
                context=context_factory(ctx),
                exclude_macros=exclude_macros,
                dev=dev,
                config=config,
            )
            if not run_slang(inputs, args=options.args):
                raise typer.Exit(1)
            typer.echo("Slang check passed")


def add_tree_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``tree`` to show the recipe's resolved Conan dependencies."""

    @app.command()
    def tree(
        ctx: typer.Context, *, path: RecipeOption = Path("conanfile.py"), dev: DevOption = False
    ) -> None:
        """Show the dependency tree. (*) marks a subtree shown above."""
        with command_errors():
            catalog = catalog_factory(ctx)
            graph = catalog.resolve(catalog.read_recipe(path), dev=dev)
            Console().print(dependency_tree(graph), soft_wrap=True)


__all__ = [
    "ConfigOption",
    "LogFileOption",
    "LogLevelOption",
    "RecipeOption",
    "RtlInitContext",
    "RtlTarget",
    "RtlTop",
    "add_init_rtl_project_command",
    "add_lock_command",
    "add_slang_command",
    "add_tree_command",
    "create_workspace_app",
    "vectra_config",
]
