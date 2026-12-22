"""RTL and physical data exposed by cell libraries and compiled memories."""

from typing import ClassVar

from vectra_physical import PhysicalData, PhysicalInputs

from vectra.api.runtime import Context, Interface


class MemoryModel(Interface):
    id = "vectra.cells.memory"
    version = "1.0"


class CellLibrary(Interface):
    id = "vectra.cells.library"
    version = "1.0"


class PhysicalLibrary(PhysicalData):
    requires: ClassVar[tuple[type[Interface], ...]] = (CellLibrary,)


class PhysicalMemory(PhysicalData):
    requires: ClassVar[tuple[type[Interface], ...]] = (MemoryModel,)


def physical_inputs(ctx: Context, *, macros: tuple[PhysicalData, ...] = ()) -> PhysicalInputs:
    """Combine the flow's macro results with direct memory and technology inputs."""
    return PhysicalInputs(
        macros=(*macros, *ctx.build_inputs.all(PhysicalMemory)),
        libraries=ctx.build_inputs.all(PhysicalLibrary),
    )
