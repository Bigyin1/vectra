"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal, overload

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.stages.lock import merge_selections
from ..errors import Conflict, InvalidPackage
from ..recipes import PackageRecipe, StageRecipe
from ..records import Record
from .definition import StageResult
from .stage import StageContext

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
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
        external = _external_roles(context.recipe, result)
        if any(
            result.outputs[key].resolve().is_relative_to(directory.resolve()) for key in external
        ):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return context.publish(result)


def _external_roles(recipe: StageRecipe, result: StageResult) -> frozenset[str]:
    return (
        recipe.stage.result.external_outputs.intersection(result.outputs) | result.external_outputs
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


def _primary_graph(context: StageContext, record: PackageInput) -> Graph | None:
    from ..._internal.stages import StageLock

    recipe = context.recipe
    path = recipe.stage_lockfile
    content = context._components_lock
    if StageLock.read_bytes(path) != content:
        raise Conflict(f"{path} changed during the stage. Run the stage again.")
    if not record.component_results and content is None:
        return context.graph if recipe._references else None
    plan = context._stage_plan
    if content is not None:
        snapshot = StageLock.parse(path, content)
        plan.validate_snapshot(context.catalog, snapshot)
        record.stage_lock = snapshot
    return context.graph


def _publish_stage(context: StageContext, result: StageResult | None) -> Record:
    _validate_publication(context, result)
    recipe = context.recipe
    if recipe.stage is not context.stage:
        raise InvalidPackage("The stage changed during the run")
    if context._working_primary is not None:
        record = recipe._publication_input()
        graph = _primary_graph(context, record)
        requirements = None
    else:
        if context._inputs is None:
            raise InvalidPackage("Publish with a context created by the stage recipe")
        record = replace(context._inputs)
        graph = context._resolved
        requirements = tuple(package.ref for package in context.upstream.values()) + tuple(
            context.private._roots.values()
        )
    record = _result_input(context, record, result)
    return recipe._publish(context.catalog, record, graph, requirements)


def _result_input(
    context: StageContext, record: PackageInput, result: StageResult | None
) -> PackageInput:
    """Prepare the same roles, payload and consumed selections for both destinations."""
    if result is None:
        context.stage._validate_declared(record)
    else:
        _prepare_result(context.recipe, record, result)
    selected = result._selected_stages if result is not None else None
    if selected is None:
        selected = context._selected_stages
    record.selected_stages = merge_selections(context._inherited_stages, selected)
    return record


def _prepare_result(recipe: StageRecipe, record: PackageInput, result: StageResult) -> None:
    external = _external_roles(recipe, result)
    if recipe.stage.result._artifacts:
        roles, files, external_names = _stage_outputs(result.outputs, external)
        payload = {**result.metadata, "outputs": roles}
    else:
        files = dict(result.outputs)
        external_names = external
        payload = dict(result.metadata)
    record.payload = recipe._package_payload(payload or None)
    recipe._set_publication_files(record, files, external_names)
