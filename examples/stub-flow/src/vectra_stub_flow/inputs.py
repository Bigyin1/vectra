"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from vectra_rtl import RtlPackage

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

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
class Rtl:
    ref: str


@dataclass(frozen=True)
class Memory:
    ref: str
    pin: bool = True


@dataclass(frozen=True)
class TechLib:
    ref: str
    pin: bool = True


@dataclass(frozen=True)
class TclScripts:
    ref: str


RtlInput = Rtl | Macro | Memory | TechLib | TclScripts
ToolInput = Input | Memory | TechLib | TclScripts


def rtl_inputs(inputs: tuple[RtlInput, ...]) -> Iterator[Input]:
    for item in inputs:
        match item:
            case Rtl(ref):
                yield Input(ref, RtlPackage, "runtime")
            case Macro(rtl, pnr):
                yield Input(rtl, RtlPackage, "runtime")
                yield Input(pnr, PhysicalModel, "dev", pin=True)
            case _:
                yield _resource(item, rtl=True)


def tool_inputs(inputs: tuple[ToolInput, ...]) -> Iterator[Input]:
    for item in inputs:
        yield item if isinstance(item, Input) else _resource(item, rtl=False)


def _resource(item: Memory | TechLib | TclScripts, *, rtl: bool) -> Input:
    scope: Literal["runtime", "build"] = "runtime" if rtl else "build"
    match item:
        case Memory(ref, pin):
            return Input(ref, CompiledMemoryPackage, scope, pin=pin)
        case TechLib(ref, pin):
            return Input(ref, TechnologyLibrary, scope, pin=pin)
        case TclScripts(ref):
            return Input(ref, Package, "dev" if rtl else "build")
        case _:
            raise InvalidPackage(f"Unsupported resource {item!r}")


def rtl(ref: str) -> Input:
    return Input(ref, RtlPackage, "build")


def dft_rtl(ref: str) -> Input:
    return Input(ref, DftRtlPackage, "build")


def netlist(ref: str) -> Input:
    from .be.packages import NetlistPackage

    return Input(ref, NetlistPackage, "build")


def scan_tcl(ref: str) -> Input:
    return Input(ref, ScanTclPackage, "build")


def pnr(ref: str, *, pin: bool = False) -> Input:
    from .be.packages import BackendResultPackage

    return Input(ref, BackendResultPackage, "build", pin=pin)
