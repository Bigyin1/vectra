"""Developer lint and simulation with local reports."""

from __future__ import annotations

from dataclasses import dataclass

from vectra_rtl import SourceList
from vectra_rtl.context import RtlContext

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON

from ..components.physical import PhysicalInputs


@dataclass(frozen=True)
class RtlChecks:
    """Run developer tools against a shared RTL context."""

    context: RtlContext

    def lint(
        self,
        *,
        module: str | None,
        physical: bool,
        target: str | None,
    ) -> dict[str, JSON]:
        """Report source files and optional macro abstracts for the lint stub."""
        sources = self.context.sources(module, target=target, exclude_macros=physical)
        report = _source_report(sources)
        layouts = PhysicalInputs(self.context).macros if physical else ()
        return {
            "check": "lint",
            **report,
            "macro_files": [
                path.name for layout in layouts for path in (layout.liberty, layout.lef)
            ],
        }

    def simulate(self, *, module: str | None, target: str) -> dict[str, JSON]:
        """Report the compilation inputs for each selected testbench invocation."""
        benches = self.context.testbench_sources(module, target=target)
        return {
            "check": "simulate",
            "testbenches": {name: _source_report(sources) for name, sources in benches.items()},
        }


def _source_report(sources: SourceList) -> dict[str, JSON]:
    if sources.tops and not sources.files:
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. A top requires HDL sources in add."
        )
    if not sources.files and not sources.vlibs:
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. Check its File Sets in sources.yaml."
        )
    return {
        "tops": list(sources.tops),
        "sources": [file.name for file in sources.files],
        "defines": list(sources.defines),
        "incdirs": [str(path) for path in sources.incdirs],
        "vlibs": [str(path) for path in sources.vlibs],
        "single_unit": sources.single_unit,
    }
