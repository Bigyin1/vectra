"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar

from vectra_rtl import RtlPackage

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

from .be.packages import BackendResultPackage, NetlistPackage
from .components.packages import CompiledMemoryPackage, TechnologyLibrary
from .dft.packages import DftRtlPackage, ScanTclPackage
from .rtl.packages import PhysicalModel


@dataclass(frozen=True)
class Macro:
    rtl: str
    pnr: str

    def __post_init__(self) -> None:
        rtl, pnr = Ref(self.rtl), Ref(self.pnr)
        if rtl.component_name and pnr.component_name and rtl.component_name != pnr.component_name:
            raise InvalidPackage(f"Macro views belong to different components: {rtl} and {pnr}")


@dataclass(frozen=True)
class _Reference:
    ref: str
    reader: ClassVar[type[Package]]
    pinned: ClassVar[bool] = False


class Rtl(_Reference):
    reader = RtlPackage


class DftRtl(_Reference):
    reader = DftRtlPackage


class Netlist(_Reference):
    reader = NetlistPackage


class ScanTcl(_Reference):
    reader = ScanTclPackage


class PnR(_Reference):
    """The layout of this design for post-layout simulation."""

    reader = BackendResultPackage


class MacroPnR(_Reference):
    """A physical dependency shared between synthesis and PnR."""

    reader = BackendResultPackage
    pinned = True


class Memory(_Reference):
    reader = CompiledMemoryPackage
    pinned = True


class PrivateMemory(Memory):
    pinned = False


class TechLib(_Reference):
    reader = TechnologyLibrary
    pinned = True


class PrivateTechLib(TechLib):
    pinned = False


class TclScripts(_Reference):
    reader = Package


RtlInput = Rtl | Macro | Memory | TechLib | TclScripts
ToolInput = Rtl | DftRtl | Netlist | ScanTcl | PnR | MacroPnR | Memory | TechLib | TclScripts


def rtl_inputs(inputs: tuple[RtlInput, ...]) -> Iterator[Input]:
    for item in inputs:
        match item:
            case Macro(rtl, pnr):
                yield Input(rtl, RtlPackage, "runtime")
                yield Input(pnr, PhysicalModel, "dev", pin=True)
            case TclScripts():
                yield Input(item.ref, item.reader, "dev")
            case Rtl() | Memory() | TechLib():
                yield Input(item.ref, item.reader, "runtime", pin=item.pinned)
            case _:
                raise InvalidPackage(f"Unsupported RTL input {item!r}")


def tool_inputs(
    inputs: tuple[ToolInput, ...], layout: type[PnR] | type[MacroPnR]
) -> Iterator[Input]:
    for item in inputs:
        if not isinstance(item, _Reference):
            raise InvalidPackage(f"Unsupported tool input {item!r}")
        if isinstance(item, (PnR, MacroPnR)) and not isinstance(item, layout):
            raise InvalidPackage(f"Use {layout.__name__} for layout input {item.ref}")
        yield Input(item.ref, item.reader, "build", pin=item.pinned)
