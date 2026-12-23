"""Commands for a Conan workspace in a flow's CLI."""

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from .._internal.packages.catalog import Catalog
from .._internal.packages.records import Ref
from .._internal.packages.workspace import Workspace
from ._options import LogFileOption, LogLevelOption, catalog_for_context, command_errors

ProjectDir = Annotated[Path, typer.Option(help="Project containing conanws.yml.")]
SourceDirectory = Annotated[
    Path | None,
    typer.Option(help="Git checkout root. The package supplies the recipe subdirectory."),
]


def _workspace(ctx: typer.Context, project_dir: Path) -> Workspace:
    return Workspace(catalog_for_context(ctx), project_dir / "conanws.yml")


def _init(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """Initialize a native workspace."""
    with command_errors():
        _workspace(ctx, project_dir).init()


def _add(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Register an existing package directory with Conan."""
    with command_errors():
        source = directory.expanduser().resolve()
        _workspace(ctx, project_dir).add(source)
        typer.echo(source)


def _open(
    ctx: typer.Context,
    ref: str,
    project_dir: ProjectDir = Path("."),
    directory: SourceDirectory = None,
) -> None:
    """Obtain a package repository and register it in the workspace."""
    with command_errors():
        typer.echo(_workspace(ctx, project_dir).open(Ref(ref), directory=directory))


def _remove(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Unregister a directory while preserving its contents."""
    with command_errors():
        _workspace(ctx, project_dir).remove(directory)
        typer.echo(f"Removed {directory}")


def _list(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """List package references and paths of registered editable packages."""
    with command_errors():
        for ref, path in sorted(_workspace(ctx, project_dir).members.items()):
            typer.echo(f"{ref}\t{path}")


def create_workspace_app(*, catalog_factory: Callable[[], Catalog] = Catalog) -> typer.Typer:
    """Build a workspace group for app.add_typer(..., name="workspace").

    The factory is called only when a command runs, never for help. It can return
    the flow's configured Catalog. Explicit Conan options select the catalog
    for that invocation.
    """
    app = typer.Typer(
        no_args_is_help=True, add_completion=False, help="Manage editable dependencies."
    )

    @app.callback()
    def configure(
        ctx: typer.Context,
        conan_home: Path | None = None,
        remote: str | None = None,
        _log_level: LogLevelOption = None,
        _log_file: LogFileOption = None,
    ) -> None:
        ctx.obj = (
            (ctx.obj or catalog_factory)
            if conan_home is None and remote is None
            else partial(Catalog, conan_home, remote=remote)
        )

    app.command("add")(_add)
    app.command("init")(_init)
    app.command("open")(_open)
    app.command("remove")(_remove)
    app.command("list")(_list)
    return app
