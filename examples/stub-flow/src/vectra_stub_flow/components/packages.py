"""Physical packages used by the stub flow."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from vectra_rtl import RtlSources

from vectra.api.runtime import Artifact, Interface, Package


class PhysicalLayout(Interface):
    id = "vectra.physical.layout"
    version = "1.0"
    lef = Artifact()
    gds = Artifact()


class TimingModels(Interface):
    id = "vectra.timing"
    version = "1.0"
    liberty = Artifact()

    @property
    def corner(self) -> str | None:
        data = self.payload
        value = data.get("corner") if isinstance(data, Mapping) else None
        return value if isinstance(value, str) else None


class MemoryModel(Interface):
    id = "stub.memory"
    version = "1.0"


class CellLibrary(Interface):
    id = "stub.techlib"
    version = "1.0"


class PhysicalPackage(Package):
    timing = TimingModels.bind()
    physical = PhysicalLayout.bind()

    @property
    def liberty(self) -> Path:
        return self.timing.liberty

    @property
    def lef(self) -> Path:
        return self.physical.lef

    @property
    def gds(self) -> Path:
        return self.physical.gds


class TechnologyLibrary(PhysicalPackage):
    rtl = RtlSources.bind()
    cells = CellLibrary.bind()


class CompiledMemoryPackage(PhysicalPackage):
    rtl = RtlSources.bind()
    memory = MemoryModel.bind()


@dataclass(frozen=True)
class PhysicalFiles:
    """One view across the selected macros and technology libraries."""

    macros: tuple[Path, ...]
    libraries: tuple[Path, ...]
