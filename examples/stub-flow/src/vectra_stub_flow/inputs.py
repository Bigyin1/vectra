"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from vectra_rtl import RtlPackage

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.runtime import Package

from .components.packages import CompiledMemoryPackage, TechnologyLibrary
from .dft.packages import DftRtlPackage, ScanTclPackage
from .rtl.packages import PhysicalModel


@dataclass(frozen=True)
class Macro:
    rtl: str
    pnr: str


@dataclass(frozen=True)
class Rtl:
    ref: str


@dataclass(frozen=True)
class Memory:
    ref: str
    propagate: bool = True


@dataclass(frozen=True)
class TechLib:
    ref: str
    propagate: bool = True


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
                yield Input(pnr, PhysicalModel, "dev", propagate=True)
            case _:
                yield _resource(item, rtl=True)


def tool_inputs(inputs: tuple[ToolInput, ...]) -> Iterator[Input]:
    for item in inputs:
        yield item if isinstance(item, Input) else _resource(item, rtl=False)


def _resource(item: Memory | TechLib | TclScripts, *, rtl: bool) -> Input:
    scope: Literal["runtime", "build"] = "runtime" if rtl else "build"
    match item:
        case Memory(ref, propagate):
            return Input(ref, CompiledMemoryPackage, scope, propagate=propagate)
        case TechLib(ref, propagate):
            return Input(ref, TechnologyLibrary, scope, propagate=propagate)
        case TclScripts(ref):
            return Input(ref, Package, "dev" if rtl else "build")
        case _:
            raise InvalidPackage(f"Unsupported resource {item!r}")


def rtl(ref: str) -> Input:
    return Input(ref, RtlPackage, "upstream")


def dft_rtl(ref: str) -> Input:
    return Input(ref, DftRtlPackage, "upstream")


def netlist(ref: str) -> Input:
    from .be.packages import NetlistPackage

    return Input(ref, NetlistPackage, "upstream")


def scan_tcl(ref: str) -> Input:
    return Input(ref, ScanTclPackage, "upstream")


def pnr(ref: str) -> Input:
    from .be.packages import BackendResultPackage

    return Input(ref, BackendResultPackage, "upstream")


def macro_pnr(ref: str) -> Input:
    from .be.packages import BackendResultPackage

    return Input(ref, BackendResultPackage, "build", propagate=True)
