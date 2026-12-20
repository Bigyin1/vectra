"""Synthesis and physical implementation with optional scan data."""

from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..common.stage import StubContext
from ..dft.packages import DftRtlPackage, ScanTclPackage
from .packages import ATPG_SIMULATION_DATA, BackendResultPackage, NetlistPackage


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
    return ctx.write_outputs(
        NetlistPackage.create(netlist=directory / "synthesis" / "netlist.v"),
        rtl=sources.files,
        include_dirs=sources.incdirs,
        defines=sources.defines,
        vlibs=sources.vlibs,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        backend_scripts=ctx.tcl_scripts,
    )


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
        BackendResultPackage.gds.role: directory / f"{basename}.gds",
        BackendResultPackage.liberty.role: directory / f"{basename}.lib",
        BackendResultPackage.lef.role: directory / f"{basename}.lef",
        BackendResultPackage.routed_netlist.role: directory / "routed.v",
    }
    if scan is not None:
        outputs[ATPG_SIMULATION_DATA] = directory / "atpg-sim-input.json"
    return ctx.write_outputs(
        StageResult(outputs),
        netlist=ctx.dependencies.one(NetlistPackage).netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan.scan_tcl} if scan is not None else {}),
    )


Synthesis = Stage("synth", NetlistPackage, SynthesisContext, run=synthesize)
PnR = Stage("pnr", BackendResultPackage, PnRContext, run=place_and_route)
