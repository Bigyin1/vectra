"""Read recipe and binary indexes without downloading package contents."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from conan.api.model import ListPattern  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.internal.errors import (  # type: ignore[import-untyped]
    ConanReferenceDoesNotExistInDB,
    NotFoundException,
)
from pydantic import BaseModel, Field, RootModel, ValidationError

from ...api.errors import CatalogError

if TYPE_CHECKING:
    from ...api.records import Ref
    from .commands import ConanCommands


class RecipeRevisions(BaseModel):
    revisions: dict[str, object] = Field(default_factory=dict)


class RecipeIndex(RootModel[dict[str, dict[str, RecipeRevisions | str]]]):
    pass


def recipe_index(payload: object) -> dict[str, RecipeRevisions]:
    result = cast(Mapping[str, object], payload)
    try:
        groups = RecipeIndex.model_validate(result["results"]).root
    except (ValidationError, KeyError) as exc:
        raise CatalogError("Conan returned an invalid recipe index") from exc
    entries: dict[str, RecipeRevisions] = {}
    for group in groups.values():
        if "error" in group:
            raise CatalogError("Could not search the package registry")
        entries.update(
            (key, value) for key, value in group.items() if isinstance(value, RecipeRevisions)
        )
    return entries


def binary_references(client: ConanCommands, reference: Ref) -> tuple[str, ...]:
    """List the native binary revisions for one exact recipe in the registry."""
    try:
        api = client._api()
        remotes = api.remotes.list(client.require_remote())
        if not remotes:
            raise CatalogError("The configured registry remote is unavailable")
        # A missing exact revision is an error in Conan's list pattern. Match
        # by prefix and check equality so the first publication can proceed.
        packages = api.list.select(ListPattern(f"{reference}*:*#*"), remote=remotes[0])
        return tuple(
            binary.repr_notime()
            for recipe, revisions in packages.items()
            if recipe.repr_notime() == str(reference)
            for binary in revisions
        )
    except (NotFoundException, ConanReferenceDoesNotExistInDB):
        return ()
    except (ConanException, OSError) as exc:
        raise CatalogError(f"Could not list binary revisions for {reference}") from exc
