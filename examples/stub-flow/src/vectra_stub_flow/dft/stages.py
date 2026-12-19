"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_rtl import SourceList

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, Record
from vectra.api.runtime import Package, Stage, StagePackage, StageResult

from ..be.packages import BackendOutput, BackendResultPackageWithScan, NetlistPackage, require_scan
from ..common.stage import StubContext
from ..rtl.stages import DesignRtlPackage
from .packages import DftOutput, DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionContext(StubContext):
    @cached_property
    def rtl_sources(self) -> SourceList:
        return self.upstream.one(DesignRtlPackage).synthesis_sources(self)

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


def generate_scan_tcl(ctx: StubContext, directory: Path) -> StageResult:
    return StageResult(
        ctx.write_outputs(
            {DftOutput.SCAN_TCL: directory / "scan.tcl"},
            netlist=ctx.upstream.one(NetlistPackage).netlist,
        )
    )


def require_atpg(package: Record | Package) -> None:
    if not isinstance(package, StagePackage) or not package.has_output(
        BackendOutput.ATPG_SIMULATION_DATA
    ):
        raise InvalidPackage(f"{package.ref} lacks ATPG simulation data")


def simulate_vectors(ctx: StubContext, directory: Path) -> StageResult:
    layout = ctx.upstream.one(BackendResultPackageWithScan)
    return StageResult(
        ctx.write_outputs(
            {DftOutput.VECTORS: directory / "vectors.json"},
            netlist=layout.routed_netlist,
            atpg_simulation_data=layout.atpg_simulation_data,
        )
    )


DftInsertion = Stage(
    name="dft-rtl",
    inputs=(DesignRtlPackage,),
    context=DftInsertionContext,
    run=insert_dft,
    result=DftRtlPackage,
)
ScanTcl = Stage(
    name="scan-tcl",
    inputs=(NetlistPackage,),
    context=StubContext,
    run=generate_scan_tcl,
    result=ScanTclPackage,
    check_input=require_scan,
)
DftSimulation = Stage(
    name="dft-sim",
    inputs=(BackendResultPackageWithScan,),
    context=StubContext,
    run=simulate_vectors,
    result=DftSimulationPackage,
    check_input=require_atpg,
)
