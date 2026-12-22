"""RTL-only readers and complete producer contracts for cell packages."""

from vectra_rtl import RtlSources

from vectra.api.runtime import Package

from . import LIBRARY, MEMORY, PhysicalLibrary, PhysicalMemory


class LibraryRtl(Package):
    requires_interfaces = (RtlSources,)
    requires_tags = (LIBRARY,)


class MemoryRtl(Package):
    requires_interfaces = (RtlSources,)
    requires_tags = (MEMORY,)


class TechnologyLibrary(PhysicalLibrary):
    requires_interfaces = (RtlSources,)


class CompiledMemory(PhysicalMemory):
    requires_interfaces = (RtlSources,)
