"""Normalize stage versions before Conan inspects a working recipe."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from ...api.records import Ref
from ..stages.component import stage_key

if TYPE_CHECKING:
    from ...api.recipes import StageRecipe


def stage_references(recipe: StageRecipe) -> tuple[str, str, dict[str, Ref]]:
    component, stage = recipe.component, recipe.definition.name
    if not component or stage == recipe.component_recipe.primary_stage.name or not recipe.upstream:
        raise InvalidPackage("A stage requires a component, a distinct stage and upstream inputs")
    result = recipe.component_recipe.package_name(component, stage)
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
    primary = recipe.component_recipe.primary_stage.name
    inputs = {}
    used = {component, result}
    for provider, value in recipe.upstream.items():
        key = stage_key(provider)
        package = (
            component if key == primary else recipe.component_recipe.package_name(component, key)
        )
        if not key or (key != primary and package in used):
            raise InvalidPackage(f"Duplicate or invalid stage package {package} for {key}")
        used.add(package)
        if not isinstance(value, str):
            raise InvalidPackage(f"Expected an exact upstream version for {key}, got {value!r}")
        version_part, marker, revision = value.partition("#")
        inputs[key] = Ref.from_fields(package, version_part, revision=revision if marker else None)
    return inputs
