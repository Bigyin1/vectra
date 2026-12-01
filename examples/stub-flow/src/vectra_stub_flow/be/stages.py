"""Stub stages for synthesis and physical implementation."""

from pathlib import Path

from ..packages import DftRtlPackage, LayoutPackage, NetlistPackage, ScanTclPackage
from .context import BackendStage


class SynthesisStage(BackendStage):
    """Synthesize DFT-ready RTL into a netlist."""

    parents = (DftRtlPackage,)
    result = NetlistPackage

    @property
    def rtl(self) -> Path:
        return self.upstream_package(DftRtlPackage).rtl

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, rtl=self.rtl)


class RouteStage(BackendStage):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    parents = (NetlistPackage, ScanTclPackage)
    result = LayoutPackage
    _uses_macro_gds = True

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    @property
    def scan_tcl(self) -> Path:
        return self.upstream_package(ScanTclPackage).scan_tcl

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, netlist=self.netlist, scan_tcl=self.scan_tcl)


STAGES = (SynthesisStage, RouteStage)
