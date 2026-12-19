"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.stages.lock import merge_selections
from ..errors import Conflict, InvalidPackage
from ..recipes import ComponentRecipe, PackageRecipe, StageRecipe
from ..records import Record
from .definition import StageResult
from .outputs import StagePackage
from .stage import StageContext

if TYPE_CHECKING:
    from ..catalog import Catalog


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    *,
    publish: bool = False,
) -> StageResult | Record:
    """Keep local results under .build or explicitly publish the validated result."""
    if isinstance(recipe, ComponentRecipe) and hasattr(recipe, "primary_stage"):
        stage = recipe.primary_stage
    elif isinstance(recipe, StageRecipe) and hasattr(recipe, "definition"):
        stage = recipe.definition
    else:
        raise InvalidPackage("Expected a component or stage recipe")
    if publish:
        if not isinstance(recipe, StageRecipe):
            raise InvalidPackage("Publish prepared primary artifacts with recipe.publish()")
        validate_release_lockfile(recipe.lockfile)
        context = stage.create_context(catalog, recipe)
        if not isinstance(context, StageContext):
            raise InvalidPackage("Expected a downstream stage context")
        with TemporaryDirectory(prefix="vectra-stage-") as temporary:
            directory = Path(temporary)
            return _publish_stage(context, stage._transform(context, directory), directory)
    context = stage.create_context(catalog, recipe)
    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{stage.name}-", dir=build_root))
    result = stage._transform(context, directory)
    stage._validate_result(result)
    return result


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


def _publish_stage(
    context: StageContext, result: StageResult, temporary: Path | None = None
) -> Record:
    run = context._run
    definition = context.definition
    if (
        run is None
        or run.recipe.definition is not definition
        or not issubclass(definition.result, StagePackage)
    ):
        raise InvalidPackage("Publish with a context created by the stage recipe")
    recipe = run.recipe
    definition._validate_result(result)
    roles, files, external_names = _stage_outputs(
        result.outputs, definition.result.external_outputs
    )
    if temporary is not None and any(
        files[name].is_relative_to(temporary) for name in external_names
    ):
        raise InvalidPackage(
            "External outputs must be stored outside the stage's temporary directory"
        )
    if not recipe.lockfile.is_file() or recipe.lockfile.read_bytes() != run.lock:
        raise Conflict(f"{recipe.lockfile} changed during the stage. Run the stage again.")
    if temporary is None:
        validate_release_lockfile(recipe.lockfile)
    record = replace(
        run.record,
        payload=recipe._package_payload({**result.metadata, "outputs": roles}),
        selected_stages=merge_selections(run.record.selected_stages, context._selected_stages),
    )
    recipe._set_publication_files(record, files, external_names)
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    return recipe._publish(context.catalog, record, run.graph, requirements)
