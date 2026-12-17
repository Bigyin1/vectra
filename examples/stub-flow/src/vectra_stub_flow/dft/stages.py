"""Stub stages for DFT insertion, scan Tcl generation and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlTarget, SourceList
from vectra.api.runtime import OutputKind, StageContext

from ..be.packages import BackendResultPackage, NetlistPackage
from ..hard_macro import DftInsertionRecipe, DftSimulationRecipe, ScanTclRecipe
from ..runtime import write_stub_outputs
from .packages import DftOutput


class DftInsertionStage(StageContext):
    """Prepare RTL for synthesis with DFT inserted."""

    recipe = DftInsertionRecipe

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Resolve sources from the direct RTL input to insertion."""
        return self.primary_sources(target=RtlTarget.SYNTH, exclude_macros=True)

    def input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.DFT_RTL: directory / "dft.sv"}
        sources = self.rtl_sources
        return write_stub_outputs(
            self,
            outputs,
            rtl_sources=sources.files,
            tops=sources.tops,
            include_dirs=sources.incdirs,
            vlibs=tuple(map(str, sources.vlibs)),
            defines=sources.defines,
        )


class ScanTclStage(StageContext):
    """Generate scan Tcl from the synthesized netlist."""

    recipe = ScanTclRecipe

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.SCAN_TCL: directory / "scan.tcl"}
        return write_stub_outputs(self, outputs, netlist=self.netlist)


class DftSimulationStage(StageContext):
    """Simulate DFT vectors on the routed netlist."""

    recipe = DftSimulationRecipe

    @property
    def netlist(self) -> Path:
        return self.upstream_package(BackendResultPackage).routed_netlist

    @property
    def atpg_simulation_data(self) -> Path:
        return self.upstream_package(BackendResultPackage).atpg_simulation_data

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.VECTORS: directory / "vectors.json"}
        return write_stub_outputs(
            self, outputs, netlist=self.netlist, atpg_simulation_data=self.atpg_simulation_data
        )
