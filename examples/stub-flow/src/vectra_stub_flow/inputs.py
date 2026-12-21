"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar, Literal

from vectra_rtl import RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

from .be.packages import BackendResultPackage, NetlistPackage
from .components.packages import CompiledMemoryPackage, TechnologyLibrary
from .dft.packages import DftRtlPackage, ScanTclPackage
from .rtl.packages import PhysicalModel


def component_name(ref: Ref | str) -> str | None:
    """Interpret the stub flow's component--stage convention."""
    package = ref.package_name if isinstance(ref, Ref) else ref
    name, separator, stage = package.partition("--")
    if separator and (not stage or stage.startswith("-") or "--" in stage):
        raise InvalidPackage(f"Expected component--stage, got {package!r}")
    return name if separator else None


def stage_ref(component: str, stage: str, version: str) -> Ref:
    ref = Ref(f"{component}--{stage}/{version}")
    if component_name(ref) != component:
        raise InvalidPackage(f"Invalid component {component!r}")
    return ref


@dataclass(frozen=True, init=False)
class Macro:
    """Pair two versions of one macro, or supply two full references by keyword."""

    rtl: str
    pnr: str

    def __init__(self, component: str | None = None, *, rtl: str, pnr: str) -> None:
        if component is not None:
            rtl_ref = stage_ref(component, Rtl.stage, rtl)
            pnr_ref = stage_ref(component, PnR.stage, pnr)
        else:
            rtl_ref, pnr_ref = Ref(rtl), Ref(pnr)
            rtl_owner, pnr_owner = component_name(rtl_ref), component_name(pnr_ref)
            if rtl_owner and pnr_owner and rtl_owner != pnr_owner:
                raise InvalidPackage(f"Macro views belong to different components: {rtl} and {pnr}")
        object.__setattr__(self, "rtl", str(rtl_ref))
        object.__setattr__(self, "pnr", str(pnr_ref))

    def rtl_inputs(self) -> Iterator[Input]:
        yield Input(self.rtl, RtlSources, "runtime")
        yield Input(self.pnr, PhysicalModel, "dev", pin=True)


@dataclass(frozen=True)
class _Reference:
    ref: str
    reader: ClassVar[type[Package]]
    pinned: ClassVar[bool] = False
    rtl_scope: ClassVar[Literal["runtime", "dev"] | None] = None

    def rtl_inputs(self) -> Iterator[Input]:
        if self.rtl_scope is None:
            raise InvalidPackage(f"Unsupported RTL input {self!r}")
        yield Input(self.ref, self.reader, self.rtl_scope, pin=self.pinned)


@dataclass(frozen=True)
class _Own:
    role: type[_Stage]
    version: str

    def resolve(self, owner: str | None) -> _Stage:
        component, separator, _ = (owner or "").partition("--")
        if not separator:
            raise InvalidPackage(f"{self.role.__name__}.own() requires a component--stage recipe")
        return self.role(str(stage_ref(component, self.role.stage, self.version)))


class _Stage(_Reference):
    stage: ClassVar[str]

    @classmethod
    def own(cls, version: str) -> _Own:
        """Refer to this stage of the consuming recipe's component."""
        return _Own(cls, version)


class Rtl(_Stage):
    stage = "rtl"
    reader = RtlSources
    rtl_scope = "runtime"


class DftRtl(_Stage):
    stage = "dft-rtl"
    reader = DftRtlPackage


class Netlist(_Stage):
    stage = "synth"
    reader = NetlistPackage


class ScanTcl(_Stage):
    stage = "scan-tcl"
    reader = ScanTclPackage


class PnR(_Stage):
    """The layout of this design for post-layout simulation."""

    stage = "pnr"
    reader = BackendResultPackage


class MacroPnR(_Reference):
    """A physical dependency shared between synthesis and PnR."""

    reader = BackendResultPackage
    pinned = True

    def __init__(self, ref: str | Ref) -> None:
        """Expand component/version. A Ref always names the exact layout package."""
        if isinstance(ref, str):
            component, _, version = ref.partition("/")
            if "--" not in component:
                ref = stage_ref(component, PnR.stage, version)
        super().__init__(str(ref))


class Memory(_Reference):
    reader = CompiledMemoryPackage
    rtl_scope = "runtime"
    pinned = True


class PrivateMemory(Memory):
    pinned = False


class TechLib(_Reference):
    reader = TechnologyLibrary
    rtl_scope = "runtime"
    pinned = True


class PrivateTechLib(TechLib):
    pinned = False


class TclScripts(_Reference):
    reader = Package
    rtl_scope = "dev"


RtlInput = Rtl | Macro | Memory | TechLib | TclScripts
ToolInput = _Own | _Stage | MacroPnR | Memory | TechLib | TclScripts


def rtl_inputs(inputs: tuple[RtlInput, ...]) -> Iterator[Input]:
    for item in inputs:
        if not isinstance(item, (_Reference, Macro)):
            raise InvalidPackage(f"Unsupported RTL input {item!r}")
        yield from item.rtl_inputs()


def tool_inputs(
    inputs: tuple[ToolInput, ...], layout: type[PnR] | type[MacroPnR], *, owner: str | None = None
) -> Iterator[Input]:
    for entry in inputs:
        item = entry.resolve(owner) if isinstance(entry, _Own) else entry
        if not isinstance(item, _Reference):
            raise InvalidPackage(f"Unsupported tool input {item!r}")
        if isinstance(item, (PnR, MacroPnR)) and not isinstance(item, layout):
            raise InvalidPackage(f"Use {layout.__name__} for layout input {item.ref}")
        inherit = (
            isinstance(item, _Stage)
            and owner is not None
            and component_name(Ref(item.ref)) == component_name(owner)
        )
        yield Input(item.ref, item.reader, "build", pin=item.pinned, inherit_pins=inherit)
