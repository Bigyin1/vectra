"""Synthesis and physical implementation with optional scan data."""

from dataclasses import dataclass
from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.stage import GeneratedRecipe, StubContext
from ..dft.packages import DftRtlPackage, ScanTclPackage
from .packages import ATPG_SIMULATION_DATA, BackendResultPackage, NetlistPackage


class SynthesisContext(StubContext):
    command = "synth"

    def validate_inputs(self) -> None:
        if len(self.upstream.all(RtlPackage)) + len(self.upstream.all(DftRtlPackage)) != 1:
            raise InvalidPackage("Synthesis requires exactly one input: rtl or dft-rtl")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> Result:
    if dft := ctx.upstream.all(DftRtlPackage):
        sources = SourceList(files=(dft[0].rtl,), target="synth")
    else:
        sources = dependency_sources(
            ctx, ctx.upstream.one(RtlPackage), target="synth", exclude_macros=True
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


@dataclass(frozen=True, kw_only=True)
class PnRContext(StubContext):
    command = "pnr"
    output_name: str

    def validate_inputs(self) -> None:
        netlist = self.upstream.one(NetlistPackage)
        scripts = self.upstream.all(ScanTclPackage)
        if len(scripts) > 1:
            raise InvalidPackage("PnR accepts at most one Scan Tcl input")
        if scripts and not self.is_ancestor(netlist, scripts[0]):
            raise InvalidPackage(f"{scripts[0].ref} does not depend on {netlist.ref}")

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)


def place_and_route(ctx: PnRContext, directory: Path) -> Result:
    scan = next(iter(ctx.upstream.all(ScanTclPackage)), None)
    basename = ctx.output_name
    outputs: dict[str, Path] = {
        BackendResultPackage.gds.role: directory / f"{basename}.gds",
        BackendResultPackage.liberty.role: directory / f"{basename}.lib",
        BackendResultPackage.lef.role: directory / f"{basename}.lef",
        BackendResultPackage.routed_netlist.role: directory / "routed.v",
    }
    if scan is not None:
        outputs[ATPG_SIMULATION_DATA] = directory / "atpg-sim-input.json"
    return ctx.write_outputs(
        Result(outputs),
        netlist=ctx.upstream.one(NetlistPackage).netlist,
        liberty=ctx.physical.liberty,
        lef=ctx.physical.lef,
        gds=ctx.physical.gds,
        backend_scripts=ctx.tcl_scripts,
        **({"scan_tcl": scan.scan_tcl} if scan is not None else {}),
    )


class SynthesisRecipe(GeneratedRecipe):
    result = NetlistPackage
    context_type = SynthesisContext
    transform = staticmethod(synthesize)


class PnRRecipe(GeneratedRecipe):
    result = BackendResultPackage
    context_type = PnRContext
    transform = staticmethod(place_and_route)
    output_name: str | None = None

    def context_options(self) -> dict[str, object]:
        return {"output_name": self.output_name or self.name}
