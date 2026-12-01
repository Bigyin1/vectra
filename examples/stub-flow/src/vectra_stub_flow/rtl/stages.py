"""RTL release and source list checks."""

from __future__ import annotations

from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import JSON, Record
from vectra.api.rtl import macro_artifacts, source_list

from ..packages import ArtifactType, LayoutPackage, StageName


def read_rtl(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


def publish(catalog: Catalog, project: RtlRecipe) -> Record:
    if project.rtl is not None and project.rtl.top is not None:
        source_list(catalog, project)
    return project.publish(catalog)


def lint(
    catalog: Catalog, project: RtlRecipe, *, module: str | None, physical: bool
) -> dict[str, JSON]:
    sources = source_list(catalog, project, module, exclude_macros=physical)
    records = macro_artifacts(catalog, sources, ArtifactType.LAYOUT.value) if physical else ()
    layouts = tuple(LayoutPackage(record) for record in records)
    return {
        "stage": StageName.RTL.value,
        "sources": [file.name for file in sources.files],
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }
