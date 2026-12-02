"""Reusable Typer commands; requires the vectra[cli] optional dependency."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from ..api.catalog import Catalog
from ..api.errors import CatalogError
from ..api.records import Ref
from ..api.workspace import Workspace

ProjectDir = Annotated[Path, typer.Option(help="Project containing conanws.yml.")]
SourceDirectory = Annotated[
    Path | None,
    typer.Option(help="Git checkout root. The package supplies the recipe subdirectory."),
]


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


class _WorkspaceCommands:
    def __init__(self, catalog_factory: Callable[[], Catalog]) -> None:
        self._catalog_factory = catalog_factory

    def init(self, project_dir: ProjectDir = Path(".")) -> None:
        """Initialize a native workspace."""
        with _command_errors():
            Workspace(self._catalog_factory(), project_dir / "conanws.yml").init()

    def add(self, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
        """Register an existing package directory with Conan."""
        with _command_errors():
            catalog = self._catalog_factory()
            source = directory.expanduser().resolve()
            workspace = Workspace(catalog, project_dir / "conanws.yml")
            workspace.add(source)
            typer.echo(source)

    def open(
        self,
        ref: str,
        project_dir: ProjectDir = Path("."),
        directory: SourceDirectory = None,
    ) -> None:
        """Obtain a package repository and register it in the workspace."""
        with _command_errors():
            catalog = self._catalog_factory()
            path = Workspace(catalog, project_dir / "conanws.yml").open(
                Ref(ref),
                directory=directory,
            )
            typer.echo(path)

    def remove(self, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
        """Unregister a directory while preserving its contents."""
        with _command_errors():
            Workspace(self._catalog_factory(), project_dir / "conanws.yml").remove(directory)
            typer.echo(f"Removed {directory}")

    def list_members(self, project_dir: ProjectDir = Path(".")) -> None:
        """List package references and paths of registered editable packages."""
        with _command_errors():
            workspace = Workspace(self._catalog_factory(), project_dir / "conanws.yml")
            for ref, path in sorted(workspace.members.items()):
                typer.echo(f"{ref}\t{path}")


def create_workspace_app(*, catalog_factory: Callable[[], Catalog] = Catalog) -> typer.Typer:
    """Build a workspace group for app.add_typer(..., name="workspace").

    The factory is called only when a command runs, never for help. It can return
    the flow's configured Catalog; by default Conan uses its normal environment.
    """
    commands = _WorkspaceCommands(catalog_factory)
    app = typer.Typer(
        no_args_is_help=True, add_completion=False, help="Manage editable dependencies."
    )
    app.command("add")(commands.add)
    app.command("init")(commands.init)
    app.command("open")(commands.open)
    app.command("remove")(commands.remove)
    app.command("list")(commands.list_members)
    return app


__all__ = ["create_workspace_app"]
