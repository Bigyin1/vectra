"""Synthesis and physical implementation with optional scan data."""

from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..common.stage import StubContext
from ..dft.packages import DftRtlPackage, ScanTclPackage
from .packages import BackendOutput, BackendResultPackage, NetlistPackage


class SynthesisContext(StubContext):
    def validate_inputs(self) -> None:
        if len(self.dependencies.all(RtlPackage)) + len(self.dependencies.all(DftRtlPackage)) != 1:
            raise InvalidPackage("Synthesis requires exactly one input: rtl or dft-rtl")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> StageResult:
    if dft := ctx.dependencies.all(DftRtlPackage):
        sources = SourceList(files=(dft[0].rtl,), target="synth")
    else:
        sources = dependency_sources(
            ctx, ctx.dependencies.one(RtlPackage), target="synth", exclude_macros=True
        )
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
        netlist = self.dependencies.one(NetlistPackage)
        scripts = self.dependencies.all(ScanTclPackage)
        if len(scripts) > 1:
            raise InvalidPackage("PnR accepts at most one Scan Tcl input")
        if scripts and not self.dependencies.is_ancestor(netlist.ref, scripts[0].ref):
            raise InvalidPackage(f"{scripts[0].ref} does not depend on {netlist.ref}")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)


def place_and_route(ctx: PnRContext, directory: Path) -> StageResult:
    scan = next(iter(ctx.dependencies.all(ScanTclPackage)), None)
    basename = getattr(ctx.recipe, "output_name", ctx.ref.package_name)
    outputs: dict[str, Path] = {
        BackendOutput.GDS: directory / f"{basename}.gds",
        BackendOutput.LIBERTY: directory / f"{basename}.lib",
        BackendOutput.LEF: directory / f"{basename}.lef",
        BackendOutput.ROUTED_NETLIST: directory / "routed.v",
    }
    if scan is not None:
        outputs[BackendOutput.ATPG_SIMULATION_DATA] = directory / "atpg-sim-input.json"
    ctx.write_outputs(
        outputs,
        netlist=ctx.dependencies.one(NetlistPackage).netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan.scan_tcl} if scan is not None else {}),
    )
    return StageResult(outputs)


Synthesis = Stage("synth", NetlistPackage, SynthesisContext, run=synthesize)
PnR = Stage("pnr", BackendResultPackage, PnRContext, run=place_and_route)
