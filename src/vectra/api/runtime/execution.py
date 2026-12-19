"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING

from ..._internal.conan.lockfile import validate_release_lockfile
from ..errors import Conflict, InvalidPackage
from ..recipes import ComponentRecipe, PackageRecipe, StageRecipe
from ..records import Record
from .definition import StageResult
from .outputs import OutputKind, StagePackage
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
        lock = recipe.lockfile.read_bytes()
        context = stage.create_context(catalog, recipe)
        if not isinstance(context, StageContext):
            raise InvalidPackage("Expected a downstream stage context")
        return _publish_stage(recipe, context, lock)
    context = stage.create_context(catalog, recipe)
    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{stage.name}-", dir=build_root))
    return stage.execute(context, directory)


def _stage_outputs(
    outputs: Mapping[OutputKind, Path], external: frozenset[OutputKind]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind.value: f"{kind.value}/{path.name}" if qualify else path.name
        for kind, path in outputs.items()
    }
    files = {roles[kind.value]: path for kind, path in outputs.items()}
    external_names = frozenset(roles[kind.value] for kind in external if kind in outputs)
    return roles, files, external_names


def _publish_stage(recipe: PackageRecipe, context: StageContext, lock: bytes) -> Record:
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    with TemporaryDirectory(prefix="vectra-stage-") as temporary:
        directory = Path(temporary)
        definition = context.definition
        result = definition.execute(context, directory)
        if not issubclass(definition.result, StagePackage):
            raise InvalidPackage(f"Invalid downstream result for {definition.name}")
        roles, files, external_names = _stage_outputs(
            result.outputs, definition.result.external_outputs
        )
        if any(files[name].is_relative_to(directory) for name in external_names):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        if not recipe.lockfile.is_file() or recipe.lockfile.read_bytes() != lock:
            raise Conflict(f"{recipe.lockfile} changed during the stage. Run the stage again.")
        record = recipe._publication_input({**result.metadata, "outputs": roles})
        record.selected_stages = context.selected_stages
        recipe._set_publication_files(record, files, external_names)
        return recipe._publish(context.catalog, record, context._stage_graph, requirements)
