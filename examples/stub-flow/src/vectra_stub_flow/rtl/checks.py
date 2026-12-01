"""Developer lint and simulation with local reports."""

from __future__ import annotations

from collections.abc import Iterable

from vectra.api.records import JSON
from vectra.api.rtl import SourceList

from .context import RtlContext


def lint(
    context: RtlContext,
    *,
    module: str | None,
    physical: bool,
    targets: Iterable[str] | None = None,
) -> dict[str, JSON]:
    """Report source files and optional macro abstracts for the lint stub."""
    sources = context.sources(module, targets=targets, exclude_macros=physical)
    layouts = context.macro_layouts(sources) if physical else ()
    return {
        "check": "lint",
        **_source_report(sources),
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }


def simulate(context: RtlContext, *, module: str | None, targets: Iterable[str]) -> dict[str, JSON]:
    """Report the compilation inputs for each selected testbench invocation."""
    benches = context.testbench_sources(module, targets=targets)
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
