"""Native editable packages and Git checkouts selected by a workspace."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ...api.errors import CatalogError, Conflict
from ..log_sections import error_detail
from .output import conan_output

if TYPE_CHECKING:
    from ..packages.repository import Repository
    from .commands import ConanCommands
    from .types import NativePackage, NativeReference, WorkspaceEntry


def _workspace_packages(
    client: ConanCommands, directory: Path | None = None
) -> dict[NativeReference, WorkspaceEntry]:
    with conan_output():
        return client.api(directory).workspace.packages() or {}


def editable(client: ConanCommands, reference: str) -> NativePackage | None:
    """Ask Conan whether the current workspace supplies this package."""
    logical = reference.split("#", 1)[0]
    try:
        packages = _workspace_packages(client)
        return next(
            (entry["conanfile"] for ref, entry in packages.items() if str(ref) == logical), None
        )
    except (ConanException, OSError) as error:
        raise CatalogError(f"Could not inspect working packages: {error_detail(error)}") from error


def open_sources(client: ConanCommands, reference: str, destination: Path) -> None:
    """Use Conan's workspace SCM checkout directly, without installing cache sources."""
    try:
        with conan_output():
            conan = client.api()
            remotes = conan.remotes.list(client.remote) if client.remote is not None else []
            destination.parent.mkdir(parents=True, exist_ok=True)
            conan.workspace.enable(False)
            conan.workspace.open(
                reference,
                remotes,
                cwd=str(destination.parent),
                folder=str(destination),
            )
    except (ConanException, OSError) as error:
        raise CatalogError(
            f"Could not obtain repository sources for {reference}: {error_detail(error)}"
        ) from error


def check_checkout(
    client: ConanCommands, directory: Path, repository: Repository, recipe_file: Path
) -> None:
    """Verify an existing checkout while allowing local file edits."""
    try:
        git = Git(client.inspect_recipe(recipe_file), str(directory))
        if (
            Path(git.get_repo_root()).resolve() == directory
            and git.get_remote_url() == repository.url
            and git.get_commit(repository=True) == repository.commit
        ):
            return
    except (CatalogError, ConanException, OSError) as exc:
        raise CatalogError(
            f"Could not obtain repository sources in {directory}: {error_detail(exc)}"
        ) from exc
    raise Conflict(
        f"Could not obtain repository sources: Git remote or commit differs in {directory}"
    )


def workspace_members(client: ConanCommands, directory: Path) -> dict[str, Path]:
    try:
        packages = _workspace_packages(client, directory)
    except (ConanException, OSError) as error:
        raise CatalogError(f"Could not read the workspace: {error_detail(error)}") from error
    return {ref.repr_notime(): Path(entry["path"]).parent for ref, entry in packages.items()}
