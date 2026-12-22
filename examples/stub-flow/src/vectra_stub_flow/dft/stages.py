"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_dft import DftRtl, DftSimulation, ScanTcl
from vectra_dft.physical import SimulationInputs, simulation_inputs
from vectra_physical import Netlist, RoutedDesign
from vectra_rtl import RtlSources
from vectra_stub_tools.reports import write_outputs

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.stage import DesignContext, GeneratedRecipe, StubContext
from ..inputs import Groups


class DftInsertionContext(DesignContext):
    command = "dft-rtl"

    def validate_inputs(self) -> None:
        if not self.design.interface_type(RtlSources.id):
            raise InvalidPackage(f"DFT insertion requires original RTL, got {self.design.ref}")
        super().validate_inputs()

    def input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}


def insert_dft(ctx: DftInsertionContext, directory: Path) -> Result:
    sources = ctx.rtl_sources
    return write_outputs(
        ctx.command,
        DftRtl.create(rtl=directory / "dft.sv"),
        rtl_sources=sources.files,
        tops=sources.tops,
        include_dirs=sources.incdirs,
        vlibs=tuple(map(str, sources.vlibs)),
        defines=sources.defines,
    )


class ScanContext(StubContext):
    command = "scan-tcl"

    @cached_property
    def netlist(self) -> Netlist:
        return self.build_inputs.group(Groups.NETLIST).one(Netlist)

    def validate_inputs(self) -> None:
        self.require_own_stage(self.netlist)


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> Result:
    return write_outputs(
        ctx.command,
        ScanTcl.create(scan_tcl=directory / "scan.tcl"),
        netlist=ctx.netlist.netlist,
    )


class SimulationContext(StubContext):
    command = "dft-sim"

    @cached_property
    def simulation(self) -> SimulationInputs:
        layout = self.build_inputs.group(Groups.LAYOUT).one(RoutedDesign)
        self.require_own_stage(layout)
        return simulation_inputs(layout)

    def validate_inputs(self) -> None:
        _ = self.simulation


def simulate_vectors(ctx: SimulationContext, directory: Path) -> Result:
    return write_outputs(
        ctx.command,
        DftSimulation.create(vectors=directory / "vectors.json"),
        netlist=ctx.simulation.routed_netlist,
        atpg_simulation_data=ctx.simulation.atpg_data,
    )


class DftInsertionRecipe(GeneratedRecipe):
    result = DftRtl
    context_type = DftInsertionContext
    transform = staticmethod(insert_dft)


class ScanTclRecipe(GeneratedRecipe):
    result = ScanTcl
    context_type = ScanContext
    transform = staticmethod(generate_scan_tcl)


class DftSimulationRecipe(GeneratedRecipe):
    own_layout = True
    result = DftSimulation
    context_type = SimulationContext
    transform = staticmethod(simulate_vectors)
