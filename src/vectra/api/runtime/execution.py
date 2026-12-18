"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING

from ..._internal.conan.lockfile import validate_release_lockfile
from ..errors import Conflict, InvalidPackage
from ..recipes import PackageRecipe
from ..records import Record
from ..stages.component import stage_key
from .outputs import OutputKind, StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from .stage import StageContext


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    stage: type[StageContext],
    *,
    publish: bool = False,
) -> dict[OutputKind, Path] | Record:
    """Keep local results under .build or explicitly publish the validated result."""
    if publish:
        validate_release_lockfile(recipe.lockfile)
        lock = recipe.lockfile.read_bytes()
        return _publish_stage(recipe, stage.from_recipe(catalog, recipe), lock)
    context = stage.from_recipe(catalog, recipe)
    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{stage_key(stage.recipe.stage)}-", dir=build_root))
    return context.execute(directory)


def _stage_outputs(
    outputs: dict[OutputKind, Path], package_type: type[StagePackage]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind.value: f"{kind.value}/{path.name}" if qualify else path.name
        for kind, path in outputs.items()
    }
    files = {roles[kind.value]: path for kind, path in outputs.items()}
    external_names = frozenset(
        roles[kind.value] for kind in package_type.external_outputs if kind in outputs
    )
    return roles, files, external_names


def _publish_stage(recipe: PackageRecipe, context: StageContext, lock: bytes) -> Record:
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    with TemporaryDirectory(prefix="vectra-stage-") as temporary:
        directory = Path(temporary)
        outputs = context.execute(directory)
        roles, files, external_names = _stage_outputs(outputs, context.recipe.result)
        if any(files[name].is_relative_to(directory) for name in external_names):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        if not recipe.lockfile.is_file() or recipe.lockfile.read_bytes() != lock:
            raise Conflict(f"{recipe.lockfile} changed during the stage. Run the stage again.")
        record = recipe._publication_input({"outputs": roles})
        record.selected_stages = context.selected_stages
        recipe._set_publication_files(record, files, external_names)
        return recipe._publish(context.catalog, record, context._stage_graph, requirements)
