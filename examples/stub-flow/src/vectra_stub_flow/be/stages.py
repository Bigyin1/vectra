"""Stub stages for synthesis and physical implementation."""

from collections.abc import Mapping
from pathlib import Path

from vectra.api.records import JSON

from ..packages import DftRtlPackage, LayoutPackage, NetlistPackage, ScanTclPackage
from ..runtime import ExtraInputs
from .context import BackendStage


class SynthesisStage(BackendStage):
    """Synthesize DFT-ready RTL into a netlist."""

    parents = (DftRtlPackage,)
    result = NetlistPackage

    def prepare(self) -> ExtraInputs:
        return self.macro_inputs(with_gds=False)

    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        rtl = self.upstream_package(DftRtlPackage).rtl
        return self._write_stub_outputs(directory, {**report, "tool_inputs": {"rtl": rtl.name}})


class RouteStage(BackendStage):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    parents = (NetlistPackage, ScanTclPackage)
    result = LayoutPackage

    def prepare(self) -> ExtraInputs:
        return self.macro_inputs(with_gds=True)

    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        netlist = self.upstream_package(NetlistPackage).netlist
        scan_tcl = self.upstream_package(ScanTclPackage).scan_tcl
        return self._write_stub_outputs(
            directory,
            {**report, "tool_inputs": {"netlist": netlist.name, "scan_tcl": scan_tcl.name}},
        )


STAGES = (SynthesisStage, RouteStage)
