"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar, Literal

import vectra_dft as dft
import vectra_physical as physical
from vectra_cells import PhysicalLibrary, PhysicalMemory
from vectra_cells.rtl import LibraryRtl, MemoryRtl
from vectra_rtl import RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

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
        yield Input(self.rtl, RtlSources, "runtime", group="macros")
        yield Input(self.pnr, PhysicalModel, "dev", pin=True, group="macros")


@dataclass(frozen=True)
class _Reference:
    ref: str
    reader: ClassVar[type[Package]]
    rtl_reader: ClassVar[type[Package] | None] = None
    group: ClassVar[str]
    pinned: ClassVar[bool] = False
    rtl_scope: ClassVar[Literal["runtime", "dev"] | None] = None

    def rtl_inputs(self) -> Iterator[Input]:
        if self.rtl_scope is None:
            raise InvalidPackage(f"Unsupported RTL input {self!r}")
        yield Input(
            self.ref,
            self.rtl_reader or self.reader,
            self.rtl_scope,
            pin=self.pinned,
            group=self.group,
        )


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
    group = "design"
    reader = RtlSources
    rtl_scope = "runtime"


class DftRtl(_Stage):
    stage = "dft-rtl"
    group = "design"
    reader = dft.DftRtl


class Netlist(_Stage):
    stage = "synth"
    group = "netlist"
    reader = physical.Netlist


class ScanTcl(_Stage):
    stage = "scan-tcl"
    group = "scan"
    reader = dft.ScanTcl


class PnR(_Stage):
    """The layout of this design for post-layout simulation."""

    stage = "pnr"
    group = "layout"
    reader = physical.PnRResult


class MacroPnR(_Reference):
    """A physical dependency shared between synthesis and PnR."""

    group = "macros"
    reader = physical.PnRResult
    pinned = True

    def __init__(self, ref: str | Ref) -> None:
        """Expand component/version. A Ref always names the exact layout package."""
        if isinstance(ref, str):
            component, _, version = ref.partition("/")
            if "--" not in component:
                ref = stage_ref(component, PnR.stage, version)
        super().__init__(str(ref))


class Memory(_Reference):
    group = "memories"
    reader = PhysicalMemory
    rtl_reader = MemoryRtl
    rtl_scope = "runtime"
    pinned = True


class PrivateMemory(Memory):
    pinned = False


class TechLib(_Reference):
    group = "technology"
    reader = PhysicalLibrary
    rtl_reader = LibraryRtl
    rtl_scope = "runtime"
    pinned = True


class PrivateTechLib(TechLib):
    pinned = False


class TclScripts(_Reference):
    group = "scripts"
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
    component = component_name(owner) if owner else None
    for entry in inputs:
        item = entry.resolve(owner) if isinstance(entry, _Own) else entry
        if not isinstance(item, _Reference):
            raise InvalidPackage(f"Unsupported tool input {item!r}")
        if isinstance(item, (PnR, MacroPnR)) and not isinstance(item, layout):
            raise InvalidPackage(f"Use {layout.__name__} for layout input {item.ref}")
        inherit = (
            isinstance(item, _Stage)
            and component is not None
            and component_name(Ref(item.ref)) == component
        )
        yield Input(
            item.ref, item.reader, "build", pin=item.pinned, inherit_pins=inherit, group=item.group
        )
