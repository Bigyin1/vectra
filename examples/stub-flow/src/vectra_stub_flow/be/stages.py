"""Synthesis and physical implementation with optional scan data."""

from dataclasses import dataclass
from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..common.stage import GeneratedRecipe, StubContext
from ..components.packages import CompiledMemoryPackage, TechnologyLibrary
from ..dft.packages import DftRtlPackage, ScanTclPackage
from .packages import ATPG_SIMULATION_DATA, BackendResultPackage, NetlistPackage


class SynthesisContext(StubContext):
    command = "synth"

    @property
    def design(self) -> RtlPackage | DftRtlPackage:
        designs: tuple[RtlPackage | DftRtlPackage, ...] = (
            *self.build_inputs.all(RtlPackage),
            *self.build_inputs.all(DftRtlPackage),
        )
        if len(designs) != 1:
            raise InvalidPackage("Synthesis requires exactly one input: rtl or dft-rtl")
        return designs[0]

    def validate_inputs(self) -> None:
        self.require_own_stage(self.design)
        self.require_pinned_inputs(BackendResultPackage, CompiledMemoryPackage, TechnologyLibrary)

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)


def synthesize(ctx: SynthesisContext, directory: Path) -> Result:
    design = ctx.design
    if isinstance(design, DftRtlPackage):
        sources = SourceList(files=(design.rtl,), target="synth")
    else:
        sources = dependency_sources(ctx, design, target="synth", exclude_macros=True)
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

    @property
    def netlist(self) -> NetlistPackage:
        return self.build_inputs.one(NetlistPackage)

    @property
    def scan(self) -> ScanTclPackage | None:
        scripts = self.build_inputs.all(ScanTclPackage)
        if len(scripts) > 1:
            raise InvalidPackage("PnR accepts at most one Scan Tcl input")
        return scripts[0] if scripts else None

    def validate_inputs(self) -> None:
        netlist, scan = self.netlist, self.scan
        self.require_own_stage(netlist)
        if scan:
            self.require_own_stage(scan)
            if not self.built_from(scan, netlist):
                raise InvalidPackage(f"{scan.ref} does not depend on {netlist.ref}")
        self.require_pinned_inputs(BackendResultPackage, CompiledMemoryPackage, TechnologyLibrary)

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)


def place_and_route(ctx: PnRContext, directory: Path) -> Result:
    scan = ctx.scan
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
        netlist=ctx.netlist.netlist,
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
