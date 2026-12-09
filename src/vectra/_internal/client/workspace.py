"""Native editable packages and Git checkouts selected by a workspace."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from conan.api.output import LEVEL_ERROR, ConanOutput  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ...api.errors import CatalogError, Conflict

if TYPE_CHECKING:
    from ..recipe import Repository
    from ..types import NativePackage, NativeReference
    from .commands import ConanCommands, _WorkspaceEntry

_WORKSPACE_OUTPUT_LOCK = RLock()


def _workspace_packages(
    client: ConanCommands, directory: Path | None = None
) -> dict[NativeReference, _WorkspaceEntry]:
    workspace = client._api(directory).workspace
    with _WORKSPACE_OUTPUT_LOCK:
        level = ConanOutput.get_output_level()
        try:
            # Conan warns about the expected dotted names during workspace validation.
            ConanOutput.set_output_level(max(level, LEVEL_ERROR))
            return workspace.packages() or {}
        finally:
            ConanOutput.set_output_level(level)


def editable(client: ConanCommands, reference: str) -> NativePackage | None:
    """Ask Conan whether the current workspace supplies this package."""
    logical = reference.split("#", 1)[0]
    try:
        packages = _workspace_packages(client)
        return next(
            (entry["conanfile"] for ref, entry in packages.items() if str(ref) == logical), None
        )
    except (ConanException, OSError) as error:
        raise CatalogError("Could not inspect working packages") from error


def open_sources(client: ConanCommands, reference: str, destination: Path) -> None:
    """Use Conan's workspace SCM checkout directly, without installing cache sources."""
    try:
        conan = client._api()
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
        raise CatalogError(f"Could not obtain repository sources for {reference}") from error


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
        raise CatalogError(f"Could not obtain repository sources in {directory}") from exc
    raise Conflict(
        f"Could not obtain repository sources: Git remote or commit differs in {directory}"
    )


def workspace_members(client: ConanCommands, directory: Path) -> dict[str, Path]:
    try:
        packages = _workspace_packages(client, directory)
    except (ConanException, OSError) as error:
        raise CatalogError("Could not read the workspace") from error
    return {ref.repr_notime(): Path(entry["path"]).parent for ref, entry in packages.items()}
