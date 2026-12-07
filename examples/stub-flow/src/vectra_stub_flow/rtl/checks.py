"""Developer lint and simulation with local reports."""

from __future__ import annotations

from pathlib import Path

from vectra.api.catalog import Catalog
from vectra.api.records import JSON, Ref
from vectra.api.rtl import SourceList

from ..be.packages import macro_layouts
from .context import RtlContext


def lint(
    context: RtlContext,
    *,
    module: str | None,
    physical: bool,
    target: str | None = None,
) -> dict[str, JSON]:
    """Report source files and optional macro abstracts for the lint stub."""
    sources = context.sources(module, target=target, exclude_macros=physical)
    layouts = context.macro_layouts(sources) if physical else ()
    return {
        "check": "lint",
        **_source_report(sources),
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }


def simulate(context: RtlContext, *, module: str | None, target: str | None) -> dict[str, JSON]:
    """Report the compilation inputs for each selected testbench invocation."""
    benches = context.testbench_sources(module, target=target)
    return {
        "check": "simulate",
        "testbenches": {name: _source_report(sources) for name, sources in benches.items()},
    }


def macro_views(catalog: Catalog, macros: tuple[Ref, ...]) -> dict[Ref, dict[str, Path]]:
    """Report the Liberty and LEF inputs also selected for physical lint."""
    return {
        layout.ref: {"liberty": layout.liberty, "lef": layout.lef}
        for layout in macro_layouts(catalog, macros)
    }


def _source_report(sources: SourceList) -> dict[str, JSON]:
    return {
        "tops": list(sources.tops),
        "sources": [file.name for file in sources.files],
        "defines": list(sources.defines),
        "incdirs": [str(path) for path in sources.incdirs],
        "vlibs": [str(path) for path in sources.vlibs],
    }
