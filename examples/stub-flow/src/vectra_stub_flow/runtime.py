"""Adapt Vectra stages to the stub tools and their JSON reports."""

from __future__ import annotations

import json
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe, StageRecipe
from vectra.api.records import JSON
from vectra.api.runtime import OutputKind, StageContext

from .hard_macro import Stage
from .packages import input_summary
from .physical import PhysicalFiles


def tcl_scripts(context: StageContext) -> tuple[Path, ...]:
    """Collect Tcl scripts from this stage's private packages."""
    return tuple(
        path
        for package in context.stage_dependencies
        for path in package.files.values()
        if path.suffix == ".tcl"
    )


def write_stub_outputs(
    context: StageContext,
    outputs: dict[OutputKind, Path],
    **tool_inputs: Path | tuple[Path | str, ...] | PhysicalFiles,
) -> dict[OutputKind, Path]:
    """Write a JSON receipt to each path chosen by the stub stage."""
    inputs: dict[str, JSON] = {}
    for name, value in tool_inputs.items():
        if isinstance(value, PhysicalFiles):
            inputs[f"macro_{name}"] = [path.name for path in value.macros]
            if value.libraries:
                inputs[f"techlib_{name}"] = [path.name for path in value.libraries]
        elif isinstance(value, Path):
            inputs[name] = value.name
        else:
            inputs[name] = [item.name if isinstance(item, Path) else item for item in value]
    receipt = {"stage": context.recipe.stage, "tool_inputs": inputs}
    for path in outputs.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({**receipt, "output": path.name}, sort_keys=True),
            encoding="utf-8",
        )
    return outputs


def lint_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    *stages: type[StageContext],
) -> dict[str, JSON]:
    """Describe the declared inputs without executing the stage."""
    name = recipe.stage if isinstance(recipe, StageRecipe) else None
    if isinstance(name, Stage):
        name = name.value
    for stage in stages:
        if stage.recipe.stage == name:
            context = stage.from_recipe(catalog, recipe)
            return {
                "stage": name,
                "rtl_anchor": str(context.primary_ref),
                "upstream": {
                    key: input_summary(package.ref, package.files)
                    for key, package in context.upstream.items()
                },
                "stage_dependencies": {
                    package.ref.package_name: input_summary(package.ref, package.files)
                    for package in context.stage_dependencies
                },
                **context.input_metadata(),
            }
    raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
