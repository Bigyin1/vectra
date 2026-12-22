"""RTL and physical data exposed by cell libraries and compiled memories."""

from vectra_physical import PhysicalData, PhysicalInputs

from vectra.api.runtime import Context

MEMORY = "compiled-memory"
LIBRARY = "technology-library"


class PhysicalLibrary(PhysicalData):
    requires_tags = (LIBRARY,)


class PhysicalMemory(PhysicalData):
    requires_tags = (MEMORY,)


def physical_inputs(ctx: Context, *, macros: tuple[PhysicalData, ...] = ()) -> PhysicalInputs:
    """Combine the flow's macro results with direct memory and technology inputs."""
    return PhysicalInputs(
        macros=(*macros, *ctx.build_inputs.all(PhysicalMemory)),
        libraries=ctx.build_inputs.all(PhysicalLibrary),
    )
