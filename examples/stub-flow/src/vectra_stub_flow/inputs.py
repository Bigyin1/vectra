"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, Literal

import vectra_dft as dft
import vectra_physical as physical
from vectra_rtl import RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

from .rtl.packages import PhysicalModel


class Groups(str, Enum):
    """Local purposes for direct inputs in Stub Flow recipes."""

    DESIGN = "design"
    MACROS = "macros"
    MEMORIES = "memories"
    TECHNOLOGY = "technology"
    NETLIST = "netlist"
    SCAN = "scan"
    LAYOUT = "layout"
    SCRIPTS = "scripts"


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


class Role:
    """Stub Flow shorthand for inputs whose meaning depends on the consuming recipe."""

    def rtl_inputs(self) -> Iterator[Input]:
        raise InvalidPackage(f"Unsupported RTL input {self!r}")

    def tool_input(self, _component: str | None, /) -> Input:
        raise InvalidPackage(f"Unsupported tool input {self!r}")


@dataclass(frozen=True, init=False)
class Macro(Role):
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
        yield Input(self.rtl, RtlSources, "runtime", group=Groups.MACROS)
        yield Input(self.pnr, PhysicalModel, "dev", pin=True, group=Groups.MACROS)


@dataclass(frozen=True)
class _Reference(Role):
    ref: str
    reader: ClassVar[type[Package]]
    rtl_reader: ClassVar[type[Package] | None] = None
    group: ClassVar[str]
    pinned: ClassVar[bool] = False
    rtl_scope: ClassVar[Literal["runtime", "dev"] | None] = None

    def tool_input(self, component: str | None, /) -> Input:
        inherit = (
            isinstance(self, _Stage)
            and component is not None
            and component_name(Ref(self.ref)) == component
        )
        return Input(
            self.ref, self.reader, "build", pin=self.pinned, inherit_pins=inherit, group=self.group
        )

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
class _Own(Role):
    role: type[_Stage]
    version: str

    def tool_input(self, component: str | None, /) -> Input:
        if component is None:
            raise InvalidPackage(f"{self.role.__name__}.own() requires a component--stage recipe")
        ref = stage_ref(component, self.role.stage, self.version)
        return self.role(str(ref)).tool_input(component)


class _Stage(_Reference):
    stage: ClassVar[str]

    @classmethod
    def own(cls, version: str) -> _Own:
        """Refer to this stage of the consuming recipe's component."""
        return _Own(cls, version)


class Rtl(_Stage):
    stage = "rtl"
    group = Groups.DESIGN
    reader = RtlSources
    rtl_scope = "runtime"


class DftRtl(_Stage):
    stage = "dft-rtl"
    group = Groups.DESIGN
    reader = dft.DftRtl


class Netlist(_Stage):
    stage = "synth"
    group = Groups.NETLIST
    reader = physical.Netlist


class ScanTcl(_Stage):
    stage = "scan-tcl"
    group = Groups.SCAN
    reader = dft.ScanTcl


class PnR(_Stage):
    """The layout of this design for post-layout simulation."""

    stage = "pnr"
    group = Groups.LAYOUT
    reader = physical.PnRResult


class MacroPnR(_Reference):
    """A physical dependency shared between synthesis and PnR."""

    group = Groups.MACROS
    reader = physical.PnRResult
    pinned = True

    def __init__(self, ref: str | Ref) -> None:
        """Expand component/version. A Ref always names the exact layout package."""
        if isinstance(ref, str):
            component, _, version = ref.partition("/")
            if component_name(component) is None:
                ref = stage_ref(component, PnR.stage, version)
        super().__init__(str(ref))


class _Cell(_Reference):
    reader = physical.PhysicalData
    rtl_reader = RtlSources
    rtl_scope = "runtime"
    pinned = True


class Memory(_Cell):
    group = Groups.MEMORIES


class PrivateMemory(Memory):
    pinned = False


class TechLib(_Cell):
    group = Groups.TECHNOLOGY


class PrivateTechLib(TechLib):
    pinned = False


class TclScripts(_Reference):
    group = Groups.SCRIPTS
    reader = Package
    rtl_scope = "dev"


def _extension_input(item: Input) -> Input:
    """Extra inputs cannot impersonate built-in roles and bypass their pin rules."""
    if item.group in tuple(Groups):
        raise InvalidPackage(f"{item.ref}: group {item.group!r} is reserved for a Stub Flow role")
    return item


def rtl_inputs(inputs: tuple[Input | Role, ...]) -> Iterator[Input]:
    for item in inputs:
        if isinstance(item, Input):
            yield _extension_input(item)
        elif isinstance(item, Role):
            yield from item.rtl_inputs()
        else:
            raise InvalidPackage(f"Unsupported RTL input {item!r}")


def tool_inputs(
    inputs: tuple[Input | Role, ...],
    layout: type[PnR] | type[MacroPnR],
    *,
    owner: str | None = None,
) -> Iterator[Input]:
    component = component_name(owner) if owner else None
    for item in inputs:
        if isinstance(item, Input):
            yield _extension_input(item)
            continue
        if not isinstance(item, Role):
            raise InvalidPackage(f"Unsupported tool input {item!r}")
        resolved = item.tool_input(component)
        if resolved.group in (Groups.MACROS, Groups.LAYOUT) and resolved.group != layout.group:
            raise InvalidPackage(f"Use {layout.__name__} for layout input {resolved.ref}")
        yield resolved
