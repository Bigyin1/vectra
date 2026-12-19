"""Normalize stage versions before Conan inspects a working recipe."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from ...api.records import Ref
from ...api.stages.component import stage_key

if TYPE_CHECKING:
    from ...api.recipes import StageRecipe


def stage_references(recipe: StageRecipe) -> tuple[str, str, dict[str, Ref]]:
    component, stage = recipe.component, recipe.stage
    if not component or not stage or stage == recipe.primary_stage or not recipe.upstream:
        raise InvalidPackage("A stage requires a component, a distinct stage and upstream inputs")
    result = recipe.package_name(component, stage_key(stage))
    if recipe.name is not None and recipe.name != result:
        raise InvalidPackage(f"Expected stage package {result}, got {recipe.name}")
    inputs = _inputs(recipe, result)
    if recipe.version is not None:
        return result, recipe.version, inputs
    versions = {ref.version for ref in inputs.values()}
    if len(versions) != 1:
        raise InvalidPackage(f"Set version explicitly for {result}: upstream versions differ")
    return result, versions.pop(), inputs


def _inputs(recipe: StageRecipe, result: str) -> dict[str, Ref]:
    component = recipe.component
    inputs = {}
    used = {component, result}
    for provider, value in recipe.upstream.items():
        key = stage_key(provider)
        package = (
            component
            if key == recipe.primary_stage
            else recipe.package_name(component, stage_key(key))
        )
        if not key or (key != recipe.primary_stage and package in used):
            raise InvalidPackage(f"Duplicate or invalid stage package {package} for {key}")
        used.add(package)
        if not isinstance(value, str):
            raise InvalidPackage(f"Expected an exact upstream version for {key}, got {value!r}")
        version_part, marker, revision = value.partition("#")
        inputs[key] = Ref.from_fields(package, version_part, revision=revision if marker else None)
    return inputs
