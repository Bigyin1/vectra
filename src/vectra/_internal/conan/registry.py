"""Read recipe and binary indexes through Conan."""

from __future__ import annotations

from typing import TYPE_CHECKING

from conan.api.model import ListPattern  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import (  # type: ignore[import-untyped]
    ConanReferenceDoesNotExistInDB,
    NotFoundException,
)

from ...api.errors import CatalogError
from ..log_sections import error_detail
from .output import conan_output

if TYPE_CHECKING:
    from .commands import ConanCommands


def list_packages(client: ConanCommands, pattern: str) -> dict[str, tuple[str, ...]]:
    """Return exact recipe references and any binary revisions requested by the pattern."""
    try:
        with conan_output():
            api = client.api(configure=True)
            remotes = api.remotes.list(client.remote) if client.remote else []
            if client.remote and not remotes:
                raise CatalogError(
                    f"The configured registry remote {client.remote!r} is unavailable"
                )
            packages = api.list.select(ListPattern(pattern), remote=next(iter(remotes), None))
        return {
            recipe.repr_notime(): tuple(binary.repr_notime() for binary in binaries)
            for recipe, binaries in packages.items()
        }
    except (NotFoundException, ConanReferenceDoesNotExistInDB):
        return {}
    except (ConanException, OSError) as exc:
        raise CatalogError(
            f"Could not list Conan packages matching {pattern}: {error_detail(exc)}"
        ) from exc
