"""RTL-only readers and complete producer contracts for cell packages."""

from vectra_rtl import RtlSources

from vectra.api.runtime import Package

from . import CellLibrary, MemoryModel, PhysicalLibrary, PhysicalMemory


class LibraryRtl(Package):
    requires = (
        RtlSources,
        CellLibrary,
    )


class MemoryRtl(Package):
    requires = (
        RtlSources,
        MemoryModel,
    )


class TechnologyLibrary(PhysicalLibrary):
    requires = (RtlSources,)


class CompiledMemory(PhysicalMemory):
    requires = (RtlSources,)
