"""Synthesis and physical implementation with optional scan data."""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from vectra_cells import PhysicalLibrary, PhysicalMemory
from vectra_dft import DftRtl, ScanTcl, scan_tcl
from vectra_physical import (
    ATPG_SIMULATION_DATA,
    Netlist,
    PhysicalLayout,
    PnRResult,
    RoutedDesign,
    TimingModels,
)
from vectra_rtl import RtlSources, SourceList, rtl

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.reports import macro_summary
from ..common.stage import GeneratedRecipe, StubContext
from ..rtl.policy import PHYSICAL_RTL


class SynthesisContext(StubContext):
    command = "synth"

    @property
    def design(self) -> RtlSources | DftRtl:
        designs = self.build_inputs.group("design").direct()
        if len(designs) == 1:
            design = designs[0]
            if isinstance(design, (RtlSources, DftRtl)):
                return design
        raise InvalidPackage("Synthesis requires exactly one input: rtl or dft-rtl")

    def validate_inputs(self) -> None:
        self.require_own_stage(self.design)
        self.require_pinned_inputs(PnRResult, PhysicalLibrary, PhysicalMemory)

    def input_metadata(self) -> dict[str, JSON]:
        return macro_summary(self.physical, self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> Result:
    design = ctx.design
    if isinstance(design, DftRtl):
        sources = SourceList(files=(design.rtl,), target="synth")
    else:
        sources = rtl.sources(ctx, root=design, target="synth", resolver=PHYSICAL_RTL)
    return ctx.write_outputs(
        Netlist.create(netlist=directory / "synthesis" / "netlist.v"),
        rtl=sources.files,
        include_dirs=sources.incdirs,
        defines=sources.defines,
        vlibs=sources.vlibs,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        backend_scripts=ctx.tcl_scripts,
    )


@dataclass(frozen=True, kw_only=True)
class PnRContext(StubContext):
    command = "pnr"
    output_name: str

    @property
    def netlist(self) -> Netlist:
        return self.build_inputs.group("netlist").one(Netlist)

    @cached_property
    def scan(self) -> ScanTcl | None:
        return scan_tcl(self, self.netlist, group="scan")

    def validate_inputs(self) -> None:
        netlist, scan = self.netlist, self.scan
        self.require_own_stage(netlist)
        if scan:
            self.require_own_stage(scan)
        self.require_pinned_inputs(PnRResult, PhysicalLibrary, PhysicalMemory)

    def input_metadata(self) -> dict[str, JSON]:
        return macro_summary(
            self.physical, self.physical.liberty, self.physical.lef, self.physical.gds
        )


def place_and_route(ctx: PnRContext, directory: Path) -> Result:
    scan = ctx.scan
    basename = ctx.output_name
    outputs: dict[str, Path] = {
        PhysicalLayout.gds.role: directory / f"{basename}.gds",
        TimingModels.liberty.role: directory / f"{basename}.lib",
        PhysicalLayout.lef.role: directory / f"{basename}.lef",
        RoutedDesign.routed_netlist.role: directory / "routed.v",
    }
    if scan is not None:
        outputs[ATPG_SIMULATION_DATA] = directory / "atpg-sim-input.json"
    return ctx.write_outputs(
        Result(outputs),
        netlist=ctx.netlist.netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan.scan_tcl} if scan is not None else {}),
    )


class SynthesisRecipe(GeneratedRecipe):
    result = Netlist
    context_type = SynthesisContext
    transform = staticmethod(synthesize)


class PnRRecipe(GeneratedRecipe):
    result = (PhysicalLayout, TimingModels, RoutedDesign)
    context_type = PnRContext
    transform = staticmethod(place_and_route)
    output_name: str | None = None

    def context_options(self) -> dict[str, object]:
        return {"output_name": self.output_name or self.name}
