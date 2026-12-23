"""Developer lint and simulation with local reports."""

from __future__ import annotations

from dataclasses import dataclass

from vectra_rtl import RtlResolver, SourceList
from vectra_rtl.context import RtlContext

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON

from ..inputs import Groups
from .packages import PhysicalModel
from .policy import PHYSICAL_RTL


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
        sources = self.context.sources(
            module, target=target, resolver=PHYSICAL_RTL if physical else RtlResolver()
        )
        report = _source_report(sources)
        layouts: tuple[PhysicalModel, ...] = (
            (
                *self.context.build_inputs.group(Groups.MACROS).all(PhysicalModel),
                *self.context.dependencies.group(Groups.MEMORIES).all(PhysicalModel),
            )
            if physical
            else ()
        )
        return {
            "check": "lint",
            **report,
            "macro_files": [
                path.name
                for layout in layouts
                for path in (layout.timing.liberty, layout.physical.lef)
            ],
        }

    def simulate(self, *, module: str | None, target: str) -> dict[str, JSON]:
        """Report the compilation inputs for each selected testbench invocation."""
        sources = self.context.sources(module, target=target)
        if sources.target != target:
            raise InvalidPackage(
                f"Simulation target {target!r} is not declared in sources.yaml. "
                "Declare it or select another target with -t."
            )
        if not sources.tops:
            raise InvalidPackage(
                f"No testbench tops for target {target!r}. "
                "Pass TOP to simulate or configure tops in sources.yaml."
            )
        inputs = _source_report(sources)
        return {
            "check": "simulate",
            "testbenches": {name: {**inputs, "tops": [name]} for name in sources.tops},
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
