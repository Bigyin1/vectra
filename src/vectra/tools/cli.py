"""Reusable Typer commands; requires the vectra[cli] optional dependency."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from .._internal.conan.lockfile import create_lockfile
from .._internal.rtl.resolution.resolver import resolve_sources
from ..api.catalog import Catalog
from ..api.errors import InvalidPackage
from ..api.recipes import RtlRecipe
from ..api.rtl import BuildContext, SourceList
from ._completion import RtlTarget, RtlTop, _empty_build_context, rtl_top_argument
from ._init import RtlInitContext, initialize_project
from ._options import (
    ConfigOption,
    LogFileOption,
    LogLevelOption,
    RecipeOption,
    catalog_for_context,
    command_errors,
    stage_lock_path,
    vectra_config,
)
from ._slang import run_check
from ._stages import add_stage_commands
from ._tree import dependency_tree
from ._workspace import create_workspace_app

_RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]
_ExcludeMacros = Annotated[
    bool, typer.Option("--exclude-macros", help="Leave out hard macro RTL models.")
]
_SlangOutput = Annotated[
    Path | None,
    typer.Option("--output", "-o", dir_okay=False, writable=True, help="Write YAML to this file."),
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
            str | None, typer.Argument(help="namespace.component (default local.<directory>).")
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
            typer.echo(
                "Next, review the files and run the flow's lock command in the project directory."
            )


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


def add_slang_command(
    app: typer.Typer,
    *,
    catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context,
    context_factory: Callable[[typer.Context], BuildContext] = _empty_build_context,
) -> None:
    """Register a full Slang check and YAML report on a flow CLI."""

    @app.command()
    def slang(  # noqa: PLR0913 - Each option maps to a CLI parameter.
        ctx: typer.Context,
        top: Annotated[str | None, rtl_top_argument(context_factory)] = None,
        *,
        path: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = None,
        exclude_macros: _ExcludeMacros = False,
        local_only: Annotated[
            bool | None,
            typer.Option(
                "--local-only/--all-packages",
                help="Hide diagnostics from dependencies. All errors still count.",
            ),
        ] = None,
        output: _SlangOutput = None,
    ) -> None:
        """Check the selected RTL and write a Slang diagnostics report."""
        config = vectra_config(ctx)
        if local_only is not None:
            options = config.slang.model_copy(update={"local_only": local_only})
            config = config.model_copy(update={"slang": options})

        def load_inputs() -> SourceList:
            catalog = catalog_factory(ctx)
            return resolve_sources(
                catalog,
                _rtl_recipe(catalog, path),
                top,
                target,
                context=context_factory(ctx),
                exclude_macros=exclude_macros,
                config=config,
            )

        with command_errors():
            run_check(load_inputs, config, output)


def add_tree_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``tree`` to show the recipe's resolved Conan dependencies."""

    @app.command()
    def tree(ctx: typer.Context, *, path: RecipeOption = Path("conanfile.py")) -> None:
        """Show the dependency tree. (*) marks a subtree shown above."""
        with command_errors():
            catalog = catalog_factory(ctx)
            graph = catalog.read_recipe(path)._resolve(catalog)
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
    "add_stage_commands",
    "add_tree_command",
    "create_workspace_app",
    "rtl_top_argument",
    "stage_lock_path",
    "vectra_config",
]
