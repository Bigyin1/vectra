"""DFT insertion, scan configuration and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra_rtl import RtlPackage, SourceList
from vectra_rtl.context import dependency_sources

from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON
from vectra.api.runtime import Result

from ..be.packages import BackendResultPackage, NetlistPackage
from ..common.stage import GeneratedRecipe, StubContext
from .packages import DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionContext(StubContext):
    command = "dft-rtl"

    def validate_inputs(self) -> None:
        self.upstream.one(RtlPackage)

    @cached_property
    def rtl_sources(self) -> SourceList:
        return dependency_sources(
            self, self.upstream.one(RtlPackage), target="synth", exclude_macros=True
        )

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
        self.upstream.one(NetlistPackage)


def generate_scan_tcl(ctx: ScanContext, directory: Path) -> Result:
    return ctx.write_outputs(
        ScanTclPackage.create(scan_tcl=directory / "scan.tcl"),
        netlist=ctx.upstream.one(NetlistPackage).netlist,
    )


class SimulationContext(StubContext):
    command = "dft-sim"

    def validate_inputs(self) -> None:
        self.atpg_data()

    def atpg_data(self) -> Path:
        layout = self.upstream.one(BackendResultPackage)
        data = layout.atpg_simulation_data
        if data is None:
            raise InvalidPackage(
                f"{layout.ref} lacks ATPG simulation data. Use a PnR release with Scan Tcl"
            )
        return data


def simulate_vectors(ctx: SimulationContext, directory: Path) -> Result:
    layout = ctx.upstream.one(BackendResultPackage)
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
    result = DftSimulationPackage
    context_type = SimulationContext
    transform = staticmethod(simulate_vectors)
