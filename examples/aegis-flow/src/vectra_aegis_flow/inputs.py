"""Typed build inputs and shared device selections for the example recipes."""

from collections.abc import Callable

from vectra_physical import Netlist

from vectra.api.recipes import Input
from vectra.api.runtime import Package

from .fabric import DeviceDescriptor, GeneratedRtl
from .fabric import fabric as fabric
from .fpga import Bitstream, Design, MappingDevice, MappingResult
from .physical import Pdk, Placement, Tapeout, Tile


def _build_input(result: type[Package]) -> Callable[[str], Input]:
    return lambda ref: Input(ref, result, "build")


pdk = _build_input(Pdk)
netlist = _build_input(Netlist)
placement = _build_input(Placement)
tapeout = _build_input(Tapeout)
descriptor = _build_input(DeviceDescriptor)
rtl = _build_input(GeneratedRtl)
mapping_device = _build_input(MappingDevice)
design = _build_input(Design)
mapping = _build_input(MappingResult)
bitstream = _build_input(Bitstream)


def tiles(*refs: str) -> tuple[Input, ...]:
    """Keep the caller's order when selecting physical tile packages."""
    return tuple(Input(ref, Tile, "build") for ref in refs)


# Concrete selections shared by the example projects.
FABRIC_REF = "aegis-fabric/1.0"
PDK = pdk("demo-pdk/1.0")
IMPLEMENTATION = (fabric(FABRIC_REF), PDK)
TILES = tiles("aegis-tile-logic/1.0", "aegis-tile-bram/1.0", "aegis-tile-io/1.0")
RTL = rtl(FABRIC_REF)
MAPPING_DEVICE = mapping_device(FABRIC_REF)
DEVICE = descriptor(FABRIC_REF)
