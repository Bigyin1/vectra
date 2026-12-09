"""Stub stages for DFT insertion, scan Tcl generation and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage, RtlTarget, SourceList

from ..be.packages import BackendResultPackage, NetlistPackage
from ..packages import OutputKind
from ..runtime import StageContext
from .packages import DftOutput, DftRtlPackage, DftSimulationPackage, ScanTclPackage


class DftInsertionStage(StageContext):
    """Prepare RTL for synthesis with DFT inserted."""

    parents = (RtlPackage,)
    result = DftRtlPackage

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Resolve sources from the direct RTL input to insertion."""
        rtl = self.upstream_package(RtlPackage)
        return rtl.sources(
            self._catalog, target=RtlTarget.SYNTHESIS, exclude_macros=True, lockfile=self.lockfile
        )

    def _extra_input_metadata(self) -> dict[str, JSON]:
        return {"sources": [path.name for path in self.rtl_sources.files]}

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.DFT_RTL: directory / "dft.sv"}
        sources = self.rtl_sources
        return self._write_stub_outputs(
            outputs,
            rtl_sources=sources.files,
            tops=sources.tops,
            include_dirs=sources.incdirs,
            vlibs=tuple(map(str, sources.vlibs)),
            defines=sources.defines,
        )


class ScanTclStage(StageContext):
    """Generate scan Tcl from the synthesized netlist."""

    parents = (NetlistPackage,)
    result = ScanTclPackage

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.SCAN_TCL: directory / "scan.tcl"}
        return self._write_stub_outputs(outputs, netlist=self.netlist)


class DftSimulationStage(StageContext):
    """Simulate DFT vectors on the routed netlist."""

    parents = (BackendResultPackage,)
    result = DftSimulationPackage

    @property
    def netlist(self) -> Path:
        return self.upstream_package(BackendResultPackage).routed_netlist

    @property
    def atpg_simulation_data(self) -> Path:
        return self.upstream_package(BackendResultPackage).atpg_simulation_data

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {DftOutput.VECTORS: directory / "vectors.json"}
        return self._write_stub_outputs(
            outputs, netlist=self.netlist, atpg_simulation_data=self.atpg_simulation_data
        )
