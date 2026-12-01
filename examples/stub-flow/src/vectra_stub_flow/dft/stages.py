"""Stub stages for DFT insertion, scan Tcl generation and vector simulation."""

from collections.abc import Mapping
from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlPackage, SourceList

from ..packages import (
    DftRtlPackage,
    DftSimulationPackage,
    LayoutPackage,
    NetlistPackage,
    ScanTclPackage,
)
from ..runtime import ExtraInputs, StageContext


class DftInsertionStage(StageContext):
    """Prepare RTL for synthesis with DFT inserted."""

    parents = (RtlPackage,)
    result = DftRtlPackage

    @cached_property
    def rtl_sources(self) -> SourceList:
        """Resolve sources from the direct RTL input to insertion."""
        rtl = self.upstream_package(RtlPackage)
        return rtl.sources(self._catalog, exclude_macros=True, lockfile=self.lockfile)

    def prepare(self) -> ExtraInputs:
        return {"sources": [path.name for path in self.rtl_sources.files]}, ()

    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        sources = tuple(path.name for path in self.rtl_sources.files)
        return self._write_stub_outputs(
            directory, {**report, "tool_inputs": {"rtl_sources": sources}}
        )


class ScanTclStage(StageContext):
    """Generate scan Tcl from the synthesized netlist."""

    parents = (NetlistPackage,)
    result = ScanTclPackage

    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        netlist = self.upstream_package(NetlistPackage).netlist
        return self._write_stub_outputs(
            directory, {**report, "tool_inputs": {"netlist": netlist.name}}
        )


class DftSimulationStage(StageContext):
    """Simulate DFT vectors on the routed netlist."""

    parents = (LayoutPackage,)
    result = DftSimulationPackage

    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        netlist = self.upstream_package(LayoutPackage).routed_netlist
        return self._write_stub_outputs(
            directory, {**report, "tool_inputs": {"netlist": netlist.name}}
        )


STAGES = (DftInsertionStage, ScanTclStage, DftSimulationStage)
