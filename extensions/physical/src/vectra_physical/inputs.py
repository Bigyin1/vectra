"""Collect physical inputs from a tool's chosen dependency group."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from vectra.api.runtime import Package
from vectra.api.runtime.dependencies import Dependencies

from .interfaces import PhysicalData, PhysicalLayout, TimingModels


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]


@dataclass(frozen=True)
class PhysicalInputs:
    """Group files consistently across tool arguments, in the order chosen by the flow."""

    macros: tuple[PhysicalData, ...]
    libraries: tuple[PhysicalData, ...]

    @property
    def liberty(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.liberty for macro in self.macros),
            tuple(library.liberty for library in self.libraries),
        )

    @property
    def lef(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.lef for macro in self.macros),
            tuple(library.lef for library in self.libraries),
        )

    @property
    def gds(self) -> PhysicalFiles:
        return PhysicalFiles(
            tuple(macro.gds for macro in self.macros),
            tuple(library.gds for library in self.libraries),
        )


def libraries(
    inputs: Dependencies, *, corner: str | None = None, transitive: bool = False
) -> tuple[TimingModels, ...]:
    """Collect timing models, selecting the corner before downloading any files."""

    def matches(package: Package) -> bool:
        return package.interface(TimingModels).corner == corner

    select = matches if corner is not None else None
    if transitive:
        return inputs.topological(interface=TimingModels, select=select)
    if select is None:
        return inputs.all(TimingModels)
    return inputs.direct(interface=TimingModels, select=select)


def layouts(inputs: Dependencies, *, transitive: bool = False) -> tuple[PhysicalLayout, ...]:
    """Collect physical layouts directly or in runtime dependency order."""
    if transitive:
        return inputs.topological(interface=PhysicalLayout)
    return inputs.all(PhysicalLayout)
