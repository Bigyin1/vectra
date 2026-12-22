"""Isolate version-specific Conan 2 workspace and exception interfaces."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Literal

from conan.api.conan_api import ConanAPI  # type: ignore[import-untyped]
from conan.api.model import RecipeReference  # type: ignore[import-untyped]
from conan.api.subapi.workspace import _load_workspace  # type: ignore[import-untyped]
from conan.internal.errors import (  # type: ignore[import-untyped]
    ConanReferenceDoesNotExistInDB,
    NotFoundException,
)
from conan.internal.graph.graph_error import (  # type: ignore[import-untyped]
    GraphConflictError,
    GraphLoopError,
    GraphMissingError,
)
from conan.internal.model.recipe_ref import ref_matches  # type: ignore[import-untyped]

from .types import NativeAPI, NativePackage


def dependency_identity(package: NativePackage) -> int:
    """Conan 2.35 wraps each dependency. A ref alone can select multiple private nodes."""
    return id(getattr(package, "_conanfile", package))


def matches_option_pattern(reference: str, key: str) -> bool:
    pattern, sep, _ = key.partition(":")
    return bool(sep and ref_matches(RecipeReference.loads(reference), pattern, is_consumer=False))


MISSING_REFERENCE = (ConanReferenceDoesNotExistInDB, NotFoundException)

__all__ = [
    "MISSING_REFERENCE",
    "GraphConflictError",
    "GraphLoopError",
    "GraphMissingError",
    "cache_workspace",
    "configure_api",
]


def configure_api(
    api: ConanAPI,
    workspace: Path | Literal[False] | None,
    core_config: tuple[str, ...],
) -> None:
    if core_config:
        api._api_helpers.set_core_confs(core_config)
    if workspace is False:
        api.workspace.enable(False)
    elif workspace is not None:
        # Conan 2.35 discovers workspaces only from cwd. Never change the process cwd.
        api.workspace._folder = str(workspace)
        api.workspace._ws = _load_workspace(str(workspace), api)


@contextmanager
def cache_workspace(api: NativeAPI, *, enabled: bool) -> Iterator[None]:
    """Reuse the workspace for the consumer and dependencies within one graph query."""
    if not enabled or api.workspace._folder is None:
        yield
        return
    packages = api.workspace.packages
    api.workspace.packages = cache(packages)
    try:
        yield
    finally:
        api.workspace.packages = packages
