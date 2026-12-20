"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..be.packages import BackendResultPackage, NetlistPackage
from ..common.stage import StubContext
from .packages import DftOutput, DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionContext(StubContext):
    def validate_inputs(self) -> None:
        self.dependencies.one(RtlPackage)

    @cached_property
    def rtl_sources(self) -> SourceList:
        return dependency_sources(
            self, self.dependencies.one(RtlPackage), target="synth", exclude_macros=True
        )

    def input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}


def insert_dft(ctx: DftInsertionContext, directory: Path) -> StageResult:
    sources = ctx.rtl_sources
    return StageResult(
        ctx.write_outputs(
            {DftOutput.DFT_RTL: directory / "dft.sv"},
            rtl_sources=sources.files,
            tops=sources.tops,
            include_dirs=sources.incdirs,
            vlibs=tuple(map(str, sources.vlibs)),
            defines=sources.defines,
        )
    )


class ScanContext(StubContext):
    def validate_inputs(self) -> None:
        self.dependencies.one(NetlistPackage)


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> StageResult:

    return StageResult(
        ctx.write_outputs(
            {DftOutput.SCAN_TCL: directory / "scan.tcl"},
            netlist=ctx.dependencies.one(NetlistPackage).netlist,
        )
    )


class SimulationContext(StubContext):
    def validate_inputs(self) -> None:
        self.atpg_data()

    def atpg_data(self) -> Path:

        layout = self.dependencies.one(BackendResultPackage)
        data = layout.atpg_simulation_data
        if data is None:
            raise InvalidPackage(
                f"{layout.ref} lacks ATPG simulation data. Use a PnR release with Scan Tcl"
            )
        return data


def simulate_vectors(ctx: SimulationContext, directory: Path) -> StageResult:

    layout = ctx.dependencies.one(BackendResultPackage)
    return StageResult(
        ctx.write_outputs(
            {DftOutput.VECTORS: directory / "vectors.json"},
            netlist=layout.routed_netlist,
            atpg_simulation_data=ctx.atpg_data(),
        )
    )


DftInsertion = Stage("dft-rtl", DftRtlPackage, DftInsertionContext, run=insert_dft)
ScanTcl = Stage("scan-tcl", ScanTclPackage, ScanContext, run=generate_scan_tcl)
DftSimulation = Stage("dft-sim", DftSimulationPackage, SimulationContext, run=simulate_vectors)
