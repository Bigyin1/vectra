"""Read recipe and binary indexes through Conan."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from conan.api.model import ListPattern, PkgReference  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import (  # type: ignore[import-untyped]
    ConanReferenceDoesNotExistInDB,
    NotFoundException,
)

from ...api.errors import CatalogError, NotFound
from ..log_sections import error_detail
from .output import conan_output

if TYPE_CHECKING:
    from .commands import ConanCommands
    from .types import _List, _Remote


def require_binary(client: ConanCommands, binary: str) -> None:
    """Check an exact stored binary without resolving today's options."""
    if binary not in binary_revisions(client, binary):
        raise NotFound(f"Missing published binary {binary}")


def binary_revisions(client: ConanCommands, binary: str) -> tuple[str, ...]:
    """Look up one package ID at an exact recipe revision, including older recipes."""
    ref = PkgReference.loads(binary.rsplit("#", 1)[0])
    with _registry(client, binary) as (index, remote):
        return tuple(pkg.repr_notime() for pkg in index.package_revisions(ref, remote=remote))
    return ()


def list_recipes(client: ConanCommands, pattern: str) -> tuple[str, ...]:
    """Return the matching recipe references, with revisions when requested."""
    with _registry(client, pattern) as (index, remote):
        packages = index.select(ListPattern(pattern), remote=remote)
        # Conan's PackagesList exposes items() but no keys().
        return tuple(entry[0].repr_notime() for entry in packages.items())
    return ()


@contextmanager
def _registry(client: ConanCommands, pattern: str) -> Iterator[tuple[_List, _Remote | None]]:
    """Treat a missing entry as an empty result and surface other Conan failures."""
    try:
        with conan_output():
            api = client.api(configure=True)
            remotes = api.remotes.list(client.remote) if client.remote else []
            if client.remote and not remotes:
                raise CatalogError(
                    f"The configured registry remote {client.remote!r} is unavailable"
                )
            try:
                yield api.list, next(iter(remotes), None)
            except (NotFoundException, ConanReferenceDoesNotExistInDB):
                return
    except (ConanException, OSError) as exc:
        raise CatalogError(
            f"Could not list Conan packages matching {pattern}: {error_detail(exc)}"
        ) from exc
