"""Native Conan lock command."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from ..._internal.conan.lockfile import create_lockfile
from ...api.catalog import Catalog
from ..common.context import catalog_for_context, command_errors

_RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]


def add_lock_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context
) -> None:
    """Register ``lock`` with the flow's catalog and native Conan lockfile format."""

    @app.command()
    def lock(
        ctx: typer.Context,
        path: _RecipePath = Path("conanfile.py"),
        *,
        dev: bool = False,
        update: Annotated[
            bool, typer.Option("--update", help="Check the remote for revisions.")
        ] = False,
    ) -> None:
        """Create or refresh conan.lock next to the recipe."""
        with command_errors():
            catalog = catalog_factory(ctx)
            typer.echo(create_lockfile(catalog._client, path.resolve(), update=update, dev=dev))
