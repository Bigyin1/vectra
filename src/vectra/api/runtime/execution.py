"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal, overload

from ..._internal.conan.lockfile import validate_release_lockfile
from ..errors import Conflict, InvalidPackage
from ..recipes import PackageRecipe
from ..records import Record
from .definition import StageResult
from .stage import StageContext

if TYPE_CHECKING:
    from ..._internal.publication.inputs import PackageInput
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
        external = _external_roles(context, result)
        if any(
            result.outputs[key].resolve().is_relative_to(directory.resolve()) for key in external
        ):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return context.publish(result)


def _external_roles(context: StageContext, result: StageResult) -> frozenset[str]:
    return (
        context.stage.result.external_outputs.intersection(result.outputs) | result.external_outputs
    )


def _stage_outputs(
    outputs: Mapping[str, Path], external: frozenset[str]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind: kind + "/" + path.name if qualify else path.name for kind, path in outputs.items()
    }
    files = {roles[kind]: path for kind, path in outputs.items()}
    external_names = frozenset(roles[kind] for kind in external)
    return roles, files, external_names


def _validate_publication(context: StageContext, result: StageResult | None) -> None:
    recipe = context.recipe
    if result is not None:
        context._check_result(result)
    elif context.stage.run is not None:
        raise InvalidPackage(
            f"Stage {context.stage.name!r} has a transformation. "
            "Pass a prepared result to ctx.publish(result)"
        )
    if not recipe.lockfile.is_file() or recipe.lockfile.read_bytes() != context._lock:
        raise Conflict(f"{recipe.lockfile} changed during the stage. Run the stage again.")
    validate_release_lockfile(recipe.lockfile)


def _publish_stage(context: StageContext, result: StageResult | None) -> Record:
    recipe = context.recipe
    if context.dev:
        raise InvalidPackage("Cannot publish from a development context")
    if recipe.stage is not context._declared_stage:
        raise Conflict("The recipe stage changed during the run. Open a new context.")
    if recipe.stage is None:
        if result is not None:
            raise InvalidPackage("A prepared result requires a stage")
        return recipe.publish(context.catalog)
    _validate_publication(context, result)
    record = recipe._publication_input()
    if result is None:
        context.stage._validate_declared(record)
    else:
        _prepare_result(context, record, result)
    graph = context.graph if recipe._references else None
    return recipe._publish(context.catalog, record, graph)


def _prepare_result(context: StageContext, record: PackageInput, result: StageResult) -> None:
    recipe = context.recipe
    external = _external_roles(context, result)
    if context.stage.result._artifacts:
        roles, files, external_names = _stage_outputs(result.outputs, external)
        payload = {**result.metadata, "outputs": roles}
    else:
        files = dict(result.outputs)
        external_names = external
        payload = dict(result.metadata)
    record.payload = recipe._package_payload(payload or None)
    recipe._set_publication_files(record, files, external_names)
