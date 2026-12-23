"""Synthesis and physical implementation with optional scan data."""

from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from vectra_dft import DftRtl, ScanTcl, scan_tcl
from vectra_dft.rtl import DftRtlProvider
from vectra_physical import (
    ATPG_SIMULATION_DATA,
    Netlist,
    PhysicalLayout,
    PnRResult,
    RoutedDesign,
    TimingModels,
)
from vectra_rtl import RtlResolver
from vectra_stub_tools.reports import write_outputs
from vectra_stub_tools.synthesis import SynthesisInputs, synthesize

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Transformation
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.reports import macro_summary
from ..common.stage import DesignContext, GeneratedRecipe, StubContext
from ..inputs import Groups
from ..rtl.policy import PHYSICAL_RTL


class SynthesisContext(DesignContext):
    command = "synth"

    @cached_property
    def resolver(self) -> RtlResolver:
        # A release can provide both original and transformed RTL.
        if self.design.interface_type(DftRtl.id):
            return replace(PHYSICAL_RTL, providers=(DftRtlProvider(),))
        return PHYSICAL_RTL

    def input_metadata(self) -> dict[str, JSON]:
        return macro_summary(self.physical, self.physical.liberty, self.physical.lef)

    @cached_property
    def synthesis_inputs(self) -> SynthesisInputs:
        return SynthesisInputs(
            sources=self.rtl_sources,
            liberty=self.physical.liberty,
            lef=self.physical.lef,
            scripts=self.tcl_scripts,
        )


def _run_synthesis(ctx: SynthesisContext, directory: Path) -> Result:
    return synthesize(ctx.synthesis_inputs, directory)


@dataclass(frozen=True, kw_only=True)
class PnRContext(StubContext):
    command = "pnr"
    output_name: str

    @property
    def netlist(self) -> Netlist:
        return self.build_inputs.group(Groups.NETLIST).one(Netlist)

    @cached_property
    def scan(self) -> ScanTcl | None:
        return scan_tcl(self, self.netlist, scripts=self.build_inputs.group(Groups.SCAN))

    def validate_inputs(self) -> None:
        netlist, scan = self.netlist, self.scan
        self.require_own_stage(netlist)
        if scan:
            self.require_own_stage(scan)
        if not netlist.is_editable:
            self._check_macro_inputs(netlist)

    def _check_macro_inputs(self, netlist: Netlist) -> None:
        previous = {
            macro.ref.package_name: macro
            for macro in self.build_dependencies(netlist).all(PnRResult)
        }
        selected = self.build_inputs.group(Groups.MACROS)
        for macro in previous.values():
            if macro.ref.package_name not in selected:
                raise InvalidPackage(
                    f"{self.ref} needs a direct macro input for {macro.ref} used by {netlist.ref}"
                )
        for macro in selected.all(PnRResult):
            used = previous.get(macro.ref.package_name)
            if used is None or (used.ref, used.package_id) != (macro.ref, macro.package_id):
                raise InvalidPackage(f"{netlist.ref} was not built directly with {macro.ref}")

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
    return write_outputs(
        ctx.command,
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
    transform = Transformation(SynthesisContext, _run_synthesis)


class PnRRecipe(GeneratedRecipe):
    result = (PhysicalLayout, TimingModels, RoutedDesign)
    transform = Transformation(PnRContext, place_and_route)
    output_name: str | None = None

    def context_options(self) -> dict[str, object]:
        return {"output_name": self.output_name or self.name}
