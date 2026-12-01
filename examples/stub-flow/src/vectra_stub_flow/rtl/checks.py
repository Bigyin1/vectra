"""Developer lint and simulation with local reports."""

from __future__ import annotations

from collections.abc import Iterable

from vectra.api.catalog import Catalog
from vectra.api.recipes import RtlRecipe
from vectra.api.records import JSON
from vectra.api.rtl import SourceList, macro_artifacts, source_list, testbench_sources

from ..packages import ArtifactType, LayoutPackage


def lint(
    catalog: Catalog,
    project: RtlRecipe,
    *,
    module: str | None,
    physical: bool,
    targets: Iterable[str] | None = None,
) -> dict[str, JSON]:
    """Report source files and optional macro abstracts for the lint stub."""
    sources = source_list(catalog, project, module, targets=targets, exclude_macros=physical)
    records = macro_artifacts(catalog, sources, ArtifactType.LAYOUT.value) if physical else ()
    layouts = tuple(LayoutPackage(record) for record in records)
    return {
        "check": "lint",
        **_source_report(sources),
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }


def simulate(
    catalog: Catalog, project: RtlRecipe, *, module: str | None, targets: Iterable[str]
) -> dict[str, JSON]:
    """Report the compilation inputs for each selected testbench invocation."""
    benches = testbench_sources(catalog, project, module, targets=targets)
    return {
        "check": "simulate",
        "testbenches": {name: _source_report(sources) for name, sources in benches.items()},
    }


def _source_report(sources: SourceList) -> dict[str, JSON]:
    return {
        "sources": [file.name for file in sources.files],
        "defines": list(sources.defines),
        "incdirs": [str(path) for path in sources.incdirs],
    }
