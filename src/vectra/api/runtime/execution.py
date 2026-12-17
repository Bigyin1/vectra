"""Run locally or publish validated stage outputs."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING

from ..errors import InvalidPackage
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
    context = stage.from_recipe(catalog, recipe)
    if publish:
        return _publish_stage(recipe, context)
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


def _publish_stage(recipe: PackageRecipe, context: StageContext) -> Record:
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
        return recipe.publish(
            context.catalog,
            files=files,
            payload={"outputs": roles},
            external_names=external_names,
            dependencies=requirements,
            selected_stages=context.selected_stages,
        )
