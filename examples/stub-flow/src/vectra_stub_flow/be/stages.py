"""Stub stages for synthesis and physical implementation."""

from functools import cached_property
from pathlib import Path

from ..dft.packages import DftRtlPackage, ScanTclPackage
from ..packages import OutputKind
from .context import BackendStage, MacroInput
from .packages import BackendOutput, BackendResultPackage, NetlistPackage


class SynthesisStage(BackendStage):
    """Synthesize DFT-ready RTL into a netlist."""

    parents = (DftRtlPackage,)
    result = NetlistPackage

    @cached_property
    def macro_inputs(self) -> tuple[MacroInput, ...]:
        """Use the Liberty and LEF files of each macro."""
        return tuple(
            MacroInput(layout.ref, layout.liberty, layout.lef) for layout in self._macro_layouts()
        )

    @property
    def rtl(self) -> Path:
        return self.upstream_package(DftRtlPackage).rtl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {
            BackendOutput.NETLIST: directory / "synthesis" / "netlist.v"
        }
        return self._write_stub_outputs(outputs, rtl=self.rtl, **self._technology_inputs())


class RouteStage(BackendStage):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    parents = (NetlistPackage, ScanTclPackage)
    result = BackendResultPackage

    @cached_property
    def macro_inputs(self) -> tuple[MacroInput, ...]:
        """Use the Liberty, LEF and GDS files of each macro."""
        return tuple(
            MacroInput(layout.ref, layout.liberty, layout.lef, gds=layout.gds)
            for layout in self._macro_layouts()
        )

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    @property
    def scan_tcl(self) -> Path:
        return self.upstream_package(ScanTclPackage).scan_tcl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        component = self.rtl_ref.component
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
            **self._technology_inputs(include_gds=True),
        )
