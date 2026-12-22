"""Hardware roles belong to the flow. Vectra only sees typed package references."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import ClassVar

import vectra_dft as dft
import vectra_physical as physical
from vectra_rtl import RtlSources

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.records import Ref
from vectra.api.runtime import Package

from ..naming import component_name, inherits_pins, stage_ref
from ..rtl.packages import PhysicalModel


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


class _FlowInput(Input):
    """An input whose group and pin settings were supplied by Stub Flow."""


def _check_input(item: Input, *, build: bool) -> None:
    if isinstance(item, _FlowInput):
        if (item.scope == "build") != build:
            expected = "build" if build else "rtl"
            raise InvalidPackage(f"{item.ref}: use the {expected} input helpers for this recipe")
    elif item.group in tuple(Groups):
        raise InvalidPackage(f"{item.ref}: group {item.group!r} is reserved for a Stub Flow role")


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
        yield Input(self.rtl, RtlSources, "runtime", group=Groups.MACROS)
        yield Input(self.pnr, PhysicalModel, "dev", pin=True, group=Groups.MACROS)


@dataclass(frozen=True)
class StageInput:
    """A previous result identified by an exact reference or a local version."""

    ref: str
    _relative: bool = field(default=False, kw_only=True)
    stage: ClassVar[str]
    group: ClassVar[Groups]
    reader: ClassVar[type[Package]]

    @classmethod
    def own(cls, version: str) -> StageInput:
        return cls(version, _relative=True)

    def resolve(self, component: str | None) -> Input:
        ref = self.ref
        if self._relative:
            if component is None:
                raise InvalidPackage(
                    f"{type(self).__name__}.own() requires a component--stage recipe"
                )
            ref = str(stage_ref(component, self.stage, self.ref))
        return Input(
            ref, self.reader, "build", inherit_pins=inherits_pins(component, ref), group=self.group
        )


class Rtl(StageInput):
    stage = "rtl"
    group = Groups.DESIGN
    reader = RtlSources


class DftRtl(StageInput):
    stage = "dft-rtl"
    group = Groups.DESIGN
    reader = dft.DftRtl


class Netlist(StageInput):
    stage = "synth"
    group = Groups.NETLIST
    reader = physical.Netlist


class ScanTcl(StageInput):
    stage = "scan-tcl"
    group = Groups.SCAN
    reader = dft.ScanTcl


class PnR(StageInput):
    """The layout of this design for post-layout simulation."""

    stage = "pnr"
    group = Groups.LAYOUT
    reader = physical.PnRResult


def rtl_inputs(inputs: tuple[Input | Macro, ...]) -> Iterator[Input]:
    for item in inputs:
        if isinstance(item, Macro):
            yield from item.rtl_inputs()
        elif isinstance(item, Input):
            _check_input(item, build=False)
            yield item
        else:
            raise InvalidPackage(
                f"Unsupported RTL input {item!r}. Use rtl.source(ref) for an RTL dependency"
            )


def tool_inputs(
    inputs: tuple[Input | StageInput, ...], *, owner: str | None = None, own_layout: bool = False
) -> Iterator[Input]:
    component = component_name(owner) if owner else None
    for item in inputs:
        if isinstance(item, StageInput):
            resolved = item.resolve(component)
        elif isinstance(item, Input):
            _check_input(item, build=True)
            resolved = item
        else:
            raise InvalidPackage(f"Unsupported tool input {item!r}")
        if resolved.group == Groups.MACROS and own_layout:
            raise InvalidPackage(f"Use PnR for layout input {resolved.ref}")
        if resolved.group == Groups.LAYOUT and not own_layout:
            raise InvalidPackage(f"Use build.macro_pnr for layout input {resolved.ref}")
        yield resolved
