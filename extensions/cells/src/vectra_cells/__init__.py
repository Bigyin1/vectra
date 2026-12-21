"""RTL and physical data exposed by cell libraries and compiled memories."""

from vectra_physical import PhysicalData, PhysicalInputs
from vectra_rtl import RtlSources

from vectra.api.runtime import Context, Interface


class MemoryModel(Interface):
    id = "vectra.cells.memory"
    version = "1.0"


class CellLibrary(Interface):
    id = "vectra.cells.library"
    version = "1.0"


class TechnologyLibrary(PhysicalData):
    rtl = RtlSources.bind()
    cells = CellLibrary.bind()


class CompiledMemory(PhysicalData):
    rtl = RtlSources.bind()
    memory = MemoryModel.bind()


def physical_inputs(ctx: Context, *, macros: tuple[PhysicalData, ...] = ()) -> PhysicalInputs:
    """Combine the flow's macro results with direct memory and technology inputs."""
    return PhysicalInputs(
        macros=(*macros, *ctx.build_inputs.all(CompiledMemory)),
        libraries=ctx.build_inputs.all(TechnologyLibrary),
    )
