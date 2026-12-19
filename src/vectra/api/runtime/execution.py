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
from ..package import Package
from ..recipes import ComponentRecipe, PackageRecipe
from ..records import Record
from .definition import StageResult
from .outputs import StagePackage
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
        if any(
            path.resolve().is_relative_to(directory.resolve())
            for path in _external(context, result)
        ):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return context.publish(result)


def _external(context: StageContext, result: StageResult) -> tuple[Path, ...]:
    reader = context.definition.result
    if not issubclass(reader, Package):
        return ()
    return tuple(path for role, path in result.outputs.items() if role in reader.external_outputs)


def _stage_outputs(
    outputs: Mapping[str, Path], external: frozenset[str]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind: kind + "/" + path.name if qualify else path.name for kind, path in outputs.items()
    }
    files = {roles[kind]: path for kind, path in outputs.items()}
    external_names = frozenset(roles[kind] for kind in external if kind in outputs)
    return roles, files, external_names


def _validate_publication(context: StageContext, result: StageResult | None) -> None:
    recipe = context.recipe
    if result is not None:
        context.definition._validate_result(result)
    if not recipe.lockfile.is_file() or recipe.lockfile.read_bytes() != context._lock:
        raise Conflict(f"{recipe.lockfile} changed during the stage. Run the stage again.")
    validate_release_lockfile(recipe.lockfile)


def _publish_stage(context: StageContext, result: StageResult | None) -> Record:
    _validate_publication(context, result)
    recipe = context.recipe
    if isinstance(recipe, ComponentRecipe):
        if recipe.definition is not context.definition:
            raise InvalidPackage("The primary stage changed during the run")
        record = recipe._publication_input()
        graph = recipe._publication_graph(context.catalog, record, context=context)
        requirements = None
    else:
        if context._inputs is None or recipe.definition is not context.definition:
            raise InvalidPackage("Publish with a context created by the stage recipe")
        record = replace(context._inputs)
        graph = context._resolved
        requirements = tuple(
            package.ref for package in (*context.upstream.values(), *context.private.values())
        )
    if result is None:
        context.definition._validate_declared(record)
    else:
        _prepare_result(context, record, result)
    record.selected_stages = merge_selections(record.selected_stages, context._selected_stages)
    return recipe._publish(context.catalog, record, graph, requirements)


def _prepare_result(context: StageContext, record: PackageInput, result: StageResult) -> None:
    recipe = context.recipe
    reader = context.definition.result
    external = reader.external_outputs if issubclass(reader, Package) else frozenset()
    if issubclass(reader, StagePackage):
        roles, files, external_names = _stage_outputs(result.outputs, external)
        payload = {**result.metadata, "outputs": roles}
    else:
        files = dict(result.outputs)
        external_names = external.intersection(files)
        payload = dict(result.metadata)
    record.payload = recipe._package_payload(payload or None)
    recipe._set_publication_files(record, files, external_names)
