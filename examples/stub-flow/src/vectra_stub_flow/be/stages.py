"""Synthesis and the two physical implementation handoffs."""

from pathlib import Path

from vectra.api.errors import Conflict
from vectra.api.records import JSON
from vectra.api.runtime import Stage, StageResult

from ..common.stage import StubContext
from ..dft.packages import ScanTclPackage
from ..rtl.stages import SynthesizableRtl
from .packages import (
    BackendOutput,
    BackendResultPackage,
    BackendResultPackageWithScan,
    NetlistPackage,
    require_scan,
)


class SynthesisContext(StubContext):
    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> StageResult:
    # The abstract input contract is used only for an isinstance check.
    rtl = ctx.upstream.one(SynthesizableRtl)  # type: ignore[type-abstract]
    sources = rtl.synthesis_sources(ctx)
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
    return NetlistPackage.create(
        netlist=outputs[BackendOutput.NETLIST], requires_scan_tcl=rtl.has_scan
    )


class PnRContext(StubContext):
    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)


def require_plain(package: object) -> None:
    if isinstance(package, NetlistPackage) and package.requires_scan_tcl:
        raise Conflict(f"{package.ref} has requires_scan_tcl=true. Use pnr-with-scan")


def place_and_route(ctx: PnRContext, directory: Path) -> StageResult:
    return _implement(ctx, directory, scan=None)


def place_and_route_with_scan(ctx: PnRContext, directory: Path) -> StageResult:
    return _implement(ctx, directory, scan=ctx.upstream.one(ScanTclPackage).scan_tcl)


def _implement(ctx: PnRContext, directory: Path, *, scan: Path | None) -> StageResult:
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
        netlist=ctx.upstream.one(NetlistPackage).netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan} if scan is not None else {}),
    )
    return StageResult(outputs)


Synthesis = Stage(
    name="synth",
    inputs=(SynthesizableRtl,),
    context=SynthesisContext,
    run=synthesize,
    result=NetlistPackage,
)
PnR = Stage(
    name="pnr",
    inputs=(NetlistPackage,),
    context=PnRContext,
    run=place_and_route,
    result=BackendResultPackage,
    check_input=require_plain,
)
PnRWithScan = Stage(
    name="pnr-with-scan",
    inputs=(NetlistPackage, ScanTclPackage),
    context=PnRContext,
    run=place_and_route_with_scan,
    result=BackendResultPackageWithScan,
    check_input=require_scan,
)
