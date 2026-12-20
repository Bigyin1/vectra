"""Pass the last successful local transformation to editable consumers."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, JsonValue

from ...api.errors import InvalidPackage
from ...api.records import JSON
from ..conan.types import resolved_options
from ..files import atomic_write
from .lock import StagePins, merge_selections

if TYPE_CHECKING:
    from ...api.recipes import StageRecipe
    from ...api.runtime import StageContext, StageResult
    from ..conan.graph import ResolvedConanGraph

log = logging.getLogger(__name__)
_RESULT = Path(".build/result.json")


class LocalResult(BaseModel):
    """Keep local paths and the producing configuration out of the Conan cache."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ref: str
    stage: str
    schema_version: str
    options: Mapping[str, str]
    upstream: Mapping[str, str]
    outputs: Mapping[str, Path]
    metadata: Mapping[str, JsonValue]
    external_outputs: frozenset[str]
    selected_stages: Mapping[str, StagePins]


def save_result(ctx: StageContext, result: StageResult) -> None:
    """Replace the workspace snapshot only after the stage completes successfully."""
    path = ctx.recipe_dir / _RESULT
    selected = merge_selections(ctx._inherited_stages, result._selected_stages or {})
    try:
        snapshot = LocalResult.model_validate(
            {
                "ref": str(ctx.ref),
                "stage": ctx.stage.name,
                "schema_version": ctx.stage._schema_version(),
                "options": ctx.options if type(ctx.recipe).options else {},
                "upstream": {key: str(item.ref) for key, item in ctx.upstream.items()},
                "outputs": {key: path.absolute() for key, path in result.outputs.items()},
                "metadata": json.loads(json.dumps(result.metadata, allow_nan=False)),
                "external_outputs": result.external_outputs,
                "selected_stages": selected,
            }
        )
        atomic_write(path, snapshot.model_dump_json(indent=2))
    except (OSError, ValueError, TypeError) as error:
        raise InvalidPackage(
            f"Cannot save local result for {ctx.ref} at {path}: {error}"
        ) from error
    log.info("Saved local result for %s at %s", ctx.ref, path)


def editable_data(graph: ResolvedConanGraph, reference: str) -> Mapping[str, object]:
    """Overlay generated files on the editable recipe without altering Conan state."""
    from ...api.recipes import StageRecipe

    recipe = graph.loaded_recipes[reference]
    data = recipe.conan_data or {}
    if not isinstance(recipe, StageRecipe) or recipe.stage.run is None:
        return data
    path = Path(recipe.recipe_folder) / _RESULT
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return data
    except OSError as error:
        raise InvalidPackage(
            f"Cannot read local result for {reference} at {path}: {error}"
        ) from error
    try:
        saved = LocalResult.model_validate_json(raw)
        _check_producer(saved, recipe, graph)
        result = _restore(recipe, saved)
    except (OSError, ValueError, InvalidPackage) as error:
        raise InvalidPackage(
            f"Cannot use local result for {reference} at {path}: {error}. "
            f"Run stage '{recipe.stage.name}' again in {path.parent.parent}"
        ) from error
    log.info("Using local result for %s from %s", reference, path)
    return {**data, **result}


def _check_producer(saved: LocalResult, recipe: StageRecipe, graph: ResolvedConanGraph) -> None:
    if saved.ref != str(recipe._package_ref) or saved.stage != recipe.stage.name:
        raise InvalidPackage(f"Result belongs to {saved.ref} ({saved.stage})")
    if saved.schema_version != recipe.stage._schema_version():
        raise InvalidPackage(f"Result schema changed from {saved.schema_version}")
    if saved.options != resolved_options(graph.package(recipe._package_ref)):
        raise InvalidPackage(f"Conan options differ from {dict(saved.options)}")
    upstream = {
        key: graph.package(ref).ref.repr_notime() for key, ref in recipe.upstream_refs.items()
    }
    if saved.upstream != upstream:
        raise InvalidPackage(f"Upstream changed from {dict(saved.upstream)} to {upstream}")


def _restore(recipe: StageRecipe, saved: LocalResult) -> dict[str, object]:
    from ...api.runtime import StageResult
    from ...api.runtime.execution import _prepare_result

    if any(not path.is_absolute() for path in saved.outputs.values()):
        raise InvalidPackage("Expected absolute local output paths")
    result = StageResult(
        saved.outputs,
        cast(Mapping[str, JSON], saved.metadata),
        external_outputs=saved.external_outputs,
    )
    recipe.stage._validate_result(result)
    record = recipe._publication_input()
    _prepare_result(recipe, record, result)
    record.selected_stages = saved.selected_stages
    return {
        "vectra": record._metadata(),
        "files": {name: str(path) for name, path in record.files.items()},
    }
