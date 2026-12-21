"""RTL and physical data exposed by cell libraries and compiled memories."""

from vectra_physical import PhysicalData, PhysicalInputs

from vectra.api.runtime import Context, Interface


class MemoryModel(Interface):
    id = "vectra.cells.memory"
    version = "1.0"


class CellLibrary(Interface):
    id = "vectra.cells.library"
    version = "1.0"


class PhysicalLibrary(PhysicalData):
    cells = CellLibrary.bind()


class PhysicalMemory(PhysicalData):
    memory = MemoryModel.bind()


def physical_inputs(ctx: Context, *, macros: tuple[PhysicalData, ...] = ()) -> PhysicalInputs:
    """Combine the flow's macro results with direct memory and technology inputs."""
    return PhysicalInputs(
        macros=(*macros, *ctx.build_inputs.all(PhysicalMemory)),
        libraries=ctx.build_inputs.all(PhysicalLibrary),
    )
