"""RTL-only readers and complete producer contracts for cell packages."""

from vectra_rtl import RtlSources

from vectra.api.runtime import Package

from . import CellLibrary, MemoryModel, PhysicalLibrary, PhysicalMemory


class LibraryRtl(Package):
    rtl = RtlSources.bind()
    cells = CellLibrary.bind()


class MemoryRtl(Package):
    rtl = RtlSources.bind()
    memory = MemoryModel.bind()


class TechnologyLibrary(PhysicalLibrary):
    rtl = RtlSources.bind()


class CompiledMemory(PhysicalMemory):
    rtl = RtlSources.bind()
