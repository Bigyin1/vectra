"""Consumers of the fabric outside the physical implementation branch."""

from pathlib import Path
from typing import ClassVar

from vectra_rtl import rtl

from vectra.api.runtime import Artifact, Context, Interface, Package, Result

from .compatibility import require_same_inputs
from .fabric import FABRIC_RTL, DeviceDescriptor, FpgaTechnology, GeneratedRtl
from .stubs import Report, emit


class Design(Interface):
    id = "aegis.user-design"
    version = "1.0"
    rtl = Artifact()
    constraints = Artifact()


class MappingDevice(Package):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (DeviceDescriptor, FpgaTechnology)


class MappingResult(Interface):
    id = "aegis.mapping"
    version = "1.0"
    mapped = Artifact()


class Bitstream(Interface):
    id = "aegis.bitstream"
    version = "1.0"
    image = Artifact()


class DeviceContext(Context):
    def validate_inputs(self) -> None:
        for previous in (*self.build_inputs.all(MappingResult), *self.build_inputs.all(Bitstream)):
            require_same_inputs(self, previous, DeviceDescriptor)


def map_design(ctx: Context, directory: Path) -> Result:
    design = ctx.build_inputs.one(Design)
    device = ctx.build_inputs.one(MappingDevice)
    technology = device.interface(FpgaTechnology)
    mapped = emit(
        directory,
        "mapped.json",
        design.rtl,
        design.constraints,
        technology.techmap,
        device.interface(DeviceDescriptor).descriptor,
    )
    return MappingResult.create(mapped=mapped)


def pack(ctx: DeviceContext, directory: Path) -> Result:
    design = ctx.build_inputs.one(MappingResult)
    device = ctx.build_inputs.one(DeviceDescriptor)
    return Bitstream.create(image=emit(directory, "blinky.bin", design.mapped, device.descriptor))


def simulate(ctx: DeviceContext, directory: Path) -> Result:
    image = ctx.build_inputs.one(Bitstream).image
    device = ctx.build_inputs.one(DeviceDescriptor)
    return Report.create(report=emit(directory, "simulation.rpt", image, device.descriptor))


def verify(ctx: Context, directory: Path) -> Result:
    fabric = ctx.build_inputs.one(GeneratedRtl)
    sources = rtl.sources(ctx, root=fabric, target="verif", resolver=FABRIC_RTL)
    return Report.create(report=emit(directory, "verification.rpt", *sources.files))
