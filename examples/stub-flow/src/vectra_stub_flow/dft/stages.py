"""Stub stages for DFT insertion, scan Tcl generation and vector simulation."""

from functools import cached_property
from pathlib import Path

from vectra.api.rtl import RtlPackage, SourceList

from ..packages import (
    BackendResultPackage,
    DftRtlPackage,
    DftSimulationPackage,
    NetlistPackage,
    ScanTclPackage,
)
from ..runtime import StageContext


class DftInsertionStage(StageContext):
    """Prepare RTL for synthesis with DFT inserted."""

    parents = (RtlPackage,)
    result = DftRtlPackage

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Resolve sources from the direct RTL input to insertion."""
        rtl = self.upstream_package(RtlPackage)
        return rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, rtl_sources=self.rtl_sources.files)


class ScanTclStage(StageContext):
    """Generate scan Tcl from the synthesized netlist."""

    parents = (NetlistPackage,)
    result = ScanTclPackage

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, netlist=self.netlist)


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

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(
            directory, netlist=self.netlist, atpg_simulation_data=self.atpg_simulation_data
        )


STAGES = (DftInsertionStage, ScanTclStage, DftSimulationStage)
