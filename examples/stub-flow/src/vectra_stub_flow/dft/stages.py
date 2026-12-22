"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_dft import DftRtl, DftSimulation, ScanTcl
from vectra_dft.physical import SimulationContext as VectorSimulationContext
from vectra_physical import Netlist
from vectra_rtl.context import RtlInputContext

from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.stage import GeneratedRecipe, StubContext
from ..inputs import PnR
from ..rtl.policy import PHYSICAL_RTL


class DftInsertionContext(RtlInputContext, StubContext):
    command = "dft-rtl"
    resolver = PHYSICAL_RTL

    def validate_inputs(self) -> None:
        super().validate_inputs()
        self.require_own_stage(self.design)

    def input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}


def insert_dft(ctx: DftInsertionContext, directory: Path) -> Result:
    sources = ctx.rtl_sources
    return ctx.write_outputs(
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
        return self.build_inputs.group("netlist").one(Netlist)

    def validate_inputs(self) -> None:
        self.require_own_stage(self.netlist)


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> Result:
    return ctx.write_outputs(
        ScanTcl.create(scan_tcl=directory / "scan.tcl"),
        netlist=ctx.netlist.netlist,
    )


class SimulationContext(VectorSimulationContext, StubContext):
    command = "dft-sim"

    def validate_inputs(self) -> None:
        self.require_own_stage(self.layout)
        super().validate_inputs()


def simulate_vectors(ctx: SimulationContext, directory: Path) -> Result:
    return ctx.write_outputs(
        DftSimulation.create(vectors=directory / "vectors.json"),
        netlist=ctx.layout.routed_netlist,
        atpg_simulation_data=ctx.atpg_data,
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
    layout_input = PnR
    result = DftSimulation
    context_type = SimulationContext
    transform = staticmethod(simulate_vectors)
