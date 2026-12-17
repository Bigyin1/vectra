"""Stub stages for synthesis and physical implementation."""

from pathlib import Path

from ..dft.packages import DftRtlPackage, ScanTclPackage
from ..packages import OutputKind
from .context import BackendStage
from .packages import BackendOutput, BackendResultPackage, NetlistPackage


class SynthesisStage(BackendStage):
    """Synthesize DFT-ready RTL into a netlist."""

    parents = (DftRtlPackage,)
    result = NetlistPackage

    @property
    def rtl(self) -> Path:
        return self.upstream_package(DftRtlPackage).rtl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {
            BackendOutput.NETLIST: directory / "synthesis" / "netlist.v"
        }
        return self._write_stub_outputs(
            outputs,
            rtl=self.rtl,
            **self._tool_inputs(),
        )


class RouteStage(BackendStage):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    parents = (NetlistPackage, ScanTclPackage)
    result = BackendResultPackage
    include_gds = True

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    @property
    def scan_tcl(self) -> Path:
        return self.upstream_package(ScanTclPackage).scan_tcl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        component = self.rtl_ref.package_name
        outputs: dict[OutputKind, Path] = {
            BackendOutput.GDS: directory / f"{component}.gds",
            BackendOutput.LIBERTY: directory / f"{component}.lib",
            BackendOutput.LEF: directory / f"{component}.lef",
            BackendOutput.ROUTED_NETLIST: directory / "routed.v",
            BackendOutput.ATPG_SIMULATION_DATA: directory / "atpg-sim-input.json",
        }
        return self._write_stub_outputs(
            outputs,
            netlist=self.netlist,
            scan_tcl=self.scan_tcl,
            **self._tool_inputs(),
        )
