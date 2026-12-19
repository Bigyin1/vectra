"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_rtl import SourceList
from vectra_rtl.context import primary_sources
from vectra_rtl.recipes import RTL

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..common.stage import StubContext
from .packages import DftOutput, DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionContext(StubContext):
    def validate_inputs(self) -> None:
        if set(self.upstream) != {RTL.name}:
            raise InvalidPackage("DFT insertion requires rtl")

    @cached_property
    def rtl_sources(self) -> SourceList:
        return primary_sources(self, target="synth", exclude_macros=True)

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
        from ..be.stages import Synthesis

        if set(self.upstream) != {Synthesis.name}:
            raise InvalidPackage("Scan Tcl requires synth")


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> StageResult:
    from ..be.stages import Synthesis

    return StageResult(
        ctx.write_outputs(
            {DftOutput.SCAN_TCL: directory / "scan.tcl"},
            netlist=ctx.upstream[Synthesis].netlist,
        )
    )


class SimulationContext(StubContext):
    def validate_inputs(self) -> None:
        from ..be.stages import PnR

        if set(self.upstream) != {PnR.name}:
            raise InvalidPackage("DFT simulation requires pnr")
        self.atpg_data()

    def atpg_data(self) -> Path:
        from ..be.stages import PnR

        layout = self.upstream[PnR]
        data = layout.atpg_simulation_data
        if data is None:
            raise InvalidPackage(
                f"{layout.ref} lacks ATPG simulation data. Use a PnR release with Scan Tcl"
            )
        return data


def simulate_vectors(ctx: SimulationContext, directory: Path) -> StageResult:
    from ..be.stages import PnR

    layout = ctx.upstream[PnR]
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
