"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal, overload

from ..._internal.conan.lockfile import validate_release_lockfile
from ..errors import InvalidPackage
from ..recipes import PackageRecipe
from ..records import Record
from .context import StageContext
from .stage import StageResult

if TYPE_CHECKING:
    from ..catalog import Catalog


@overload
def run_stage(
    catalog: Catalog, recipe: PackageRecipe, *, publish: Literal[False] = False
) -> StageResult: ...


@overload
def run_stage(catalog: Catalog, recipe: PackageRecipe, *, publish: Literal[True]) -> Record: ...


@overload
def run_stage(
    catalog: Catalog, recipe: PackageRecipe, *, publish: bool
) -> StageResult | Record: ...


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    *,
    publish: bool = False,
) -> StageResult | Record:
    """Run the same transformation locally or publish its result from a temporary directory."""
    if publish:
        validate_release_lockfile(recipe.lockfile)
    context = catalog.context(recipe, expected=StageContext)
    if not publish:
        return context.run()
    with TemporaryDirectory(prefix="vectra-stage-") as temporary:
        directory = Path(temporary)
        result = context.run(directory)
        external = context.stage._external_roles(result)
        if any(
            result.outputs[key].resolve().is_relative_to(directory.resolve()) for key in external
        ):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return context.publish(result)
