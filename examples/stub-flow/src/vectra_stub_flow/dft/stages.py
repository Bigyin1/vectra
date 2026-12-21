"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..be.packages import ATPG_SIMULATION_DATA, BackendResultPackage, NetlistPackage
from ..common.stage import GeneratedRecipe, StubContext
from ..inputs import PnR
from .packages import DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionContext(StubContext):
    command = "dft-rtl"

    @property
    def design(self) -> RtlPackage:
        return self.build_inputs.one(RtlPackage)

    def validate_inputs(self) -> None:
        self.require_own_stage(self.design)

    @cached_property
    def rtl_sources(self) -> SourceList:
        return dependency_sources(self, self.design, target="synth", exclude_macros=True)

    def input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}


def insert_dft(ctx: DftInsertionContext, directory: Path) -> Result:
    sources = ctx.rtl_sources
    return ctx.write_outputs(
        DftRtlPackage.create(rtl=directory / "dft.sv"),
        rtl_sources=sources.files,
        tops=sources.tops,
        include_dirs=sources.incdirs,
        vlibs=tuple(map(str, sources.vlibs)),
        defines=sources.defines,
    )


class ScanContext(StubContext):
    command = "scan-tcl"

    def validate_inputs(self) -> None:
        self.require_own_stage(self.build_inputs.one(NetlistPackage))


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> Result:
    return ctx.write_outputs(
        ScanTclPackage.create(scan_tcl=directory / "scan.tcl"),
        netlist=ctx.build_inputs.one(NetlistPackage).netlist,
    )


class SimulationContext(StubContext):
    command = "dft-sim"

    def validate_inputs(self) -> None:
        layout = self.build_inputs.one(BackendResultPackage)
        self.require_own_stage(layout)
        if not layout.has_output(ATPG_SIMULATION_DATA):
            raise InvalidPackage(
                f"{layout.ref} lacks ATPG simulation data. Use a PnR release with Scan Tcl"
            )

    def atpg_data(self) -> Path:
        return self.build_inputs.one(BackendResultPackage).file(ATPG_SIMULATION_DATA)


def simulate_vectors(ctx: SimulationContext, directory: Path) -> Result:
    layout = ctx.build_inputs.one(BackendResultPackage)
    return ctx.write_outputs(
        DftSimulationPackage.create(vectors=directory / "vectors.json"),
        netlist=layout.routed_netlist,
        atpg_simulation_data=ctx.atpg_data(),
    )


class DftInsertionRecipe(GeneratedRecipe):
    result = DftRtlPackage
    context_type = DftInsertionContext
    transform = staticmethod(insert_dft)


class ScanTclRecipe(GeneratedRecipe):
    result = ScanTclPackage
    context_type = ScanContext
    transform = staticmethod(generate_scan_tcl)


class DftSimulationRecipe(GeneratedRecipe):
    layout_input = PnR
    result = DftSimulationPackage
    context_type = SimulationContext
    transform = staticmethod(simulate_vectors)
