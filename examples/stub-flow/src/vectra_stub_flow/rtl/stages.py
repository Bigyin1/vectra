"""RTL publishing and tool stubs for lint and simulation."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import JSON, Record
from vectra.api.rtl import SourceList, macro_artifacts, source_list, testbench_sources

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
    catalog: Catalog,
    project: RtlRecipe,
    *,
    module: str | None,
    physical: bool,
    targets: Iterable[str] | None = None,
) -> dict[str, JSON]:
    sources = source_list(catalog, project, module, targets=targets, exclude_macros=physical)
    records = macro_artifacts(catalog, sources, ArtifactType.LAYOUT.value) if physical else ()
    layouts = tuple(LayoutPackage(record) for record in records)
    return {
        "stage": StageName.RTL.value,
        **_source_report(sources),
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }


def simulate(
    catalog: Catalog, project: RtlRecipe, *, module: str | None, targets: Iterable[str]
) -> dict[str, JSON]:
    """Report the compilation inputs for each selected testbench invocation."""
    benches = testbench_sources(catalog, project, module, targets=targets)
    return {
        "stage": StageName.RTL.value,
        "testbenches": {name: _source_report(sources) for name, sources in benches.items()},
    }


def _source_report(sources: SourceList) -> dict[str, JSON]:
    return {
        "sources": [file.name for file in sources.files],
        "defines": list(sources.defines),
        "incdirs": [str(path) for path in sources.incdirs],
    }
