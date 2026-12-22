"""Consumers of the fabric outside the physical implementation branch."""

from pathlib import Path

from vectra_rtl import rtl

from vectra.api.runtime import Artifact, Context, Interface, Result

from .fabric import FABRIC_RTL, DeviceDescriptor, FpgaTechnology, GeneratedRtl
from .stubs import Report, emit


class Design(Interface):
    id = "aegis.user-design"
    version = "1.0"
    rtl = Artifact()
    constraints = Artifact()


class MappingResult(Interface):
    id = "aegis.mapping"
    version = "1.0"
    mapped = Artifact()


class Bitstream(Interface):
    id = "aegis.bitstream"
    version = "1.0"
    image = Artifact()


class DeviceContext(Context):
    @property
    def device(self) -> DeviceDescriptor:
        return self.build_inputs.one(DeviceDescriptor)


def map_design(ctx: DeviceContext, directory: Path) -> Result:
    design = ctx.build_inputs.one(Design)
    technology = ctx.device.interface(FpgaTechnology)
    mapped = emit(
        directory,
        "mapped.json",
        design.rtl,
        design.constraints,
        technology.techmap,
        ctx.device.descriptor,
    )
    return MappingResult.create(mapped=mapped)


def pack(ctx: DeviceContext, directory: Path) -> Result:
    design = ctx.build_inputs.one(MappingResult)
    return Bitstream.create(
        image=emit(directory, "blinky.bin", design.mapped, ctx.device.descriptor)
    )


def simulate(ctx: DeviceContext, directory: Path) -> Result:
    image = ctx.build_inputs.one(Bitstream).image
    return Report.create(report=emit(directory, "simulation.rpt", image, ctx.device.descriptor))


def verify(ctx: Context, directory: Path) -> Result:
    fabric = ctx.build_inputs.one(GeneratedRtl)
    sources = rtl.sources(ctx, root=fabric, target="verif", resolver=FABRIC_RTL)
    return Report.create(report=emit(directory, "verification.rpt", *sources.files))
