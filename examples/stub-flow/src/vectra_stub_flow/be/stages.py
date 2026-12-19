"""Synthesis and physical implementation with optional scan data."""

from pathlib import Path

from vectra_rtl import SourceList
from vectra_rtl.context import primary_sources
from vectra_rtl.recipes import RTL

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..common.stage import StubContext
from ..dft.stages import DftInsertion, ScanTcl
from .packages import BackendOutput, BackendResultPackage, NetlistPackage


class SynthesisContext(StubContext):
    def validate_inputs(self) -> None:
        if set(self.upstream) not in ({RTL.name}, {DftInsertion.name}):
            raise InvalidPackage("Synthesis requires exactly one input: rtl or dft-rtl")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> StageResult:
    if DftInsertion.name in ctx.upstream:
        sources = SourceList(files=(ctx.upstream[DftInsertion].rtl,), target="synth")
    else:
        sources = primary_sources(ctx, target="synth", exclude_macros=True)
    outputs = ctx.write_outputs(
        {BackendOutput.NETLIST: directory / "synthesis" / "netlist.v"},
        rtl=sources.files,
        include_dirs=sources.incdirs,
        defines=sources.defines,
        vlibs=sources.vlibs,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        backend_scripts=ctx.tcl_scripts,
    )
    return NetlistPackage.create(netlist=outputs[BackendOutput.NETLIST])


class PnRContext(StubContext):
    def validate_inputs(self) -> None:
        if set(self.upstream) not in ({Synthesis.name}, {Synthesis.name, ScanTcl.name}):
            raise InvalidPackage("PnR requires synth with optional scan-tcl")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)


def place_and_route(ctx: PnRContext, directory: Path) -> StageResult:
    scan = ctx.upstream[ScanTcl].scan_tcl if ScanTcl.name in ctx.upstream else None
    component = ctx.primary_ref.package_name
    outputs: dict[str, Path] = {
        BackendOutput.GDS: directory / f"{component}.gds",
        BackendOutput.LIBERTY: directory / f"{component}.lib",
        BackendOutput.LEF: directory / f"{component}.lef",
        BackendOutput.ROUTED_NETLIST: directory / "routed.v",
    }
    if scan is not None:
        outputs[BackendOutput.ATPG_SIMULATION_DATA] = directory / "atpg-sim-input.json"
    ctx.write_outputs(
        outputs,
        netlist=ctx.upstream[Synthesis].netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan} if scan is not None else {}),
    )
    return StageResult(outputs)


Synthesis = Stage("synth", NetlistPackage, SynthesisContext, run=synthesize)
PnR = Stage("pnr", BackendResultPackage, PnRContext, run=place_and_route)
