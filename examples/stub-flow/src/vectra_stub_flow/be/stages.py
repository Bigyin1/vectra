"""Stub stages for synthesis and physical implementation."""

from functools import cached_property
from pathlib import Path

from ..packages import BackendResultPackage, DftRtlPackage, NetlistPackage, ScanTclPackage
from ..runtime import MacroInput
from .context import BackendStage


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

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, rtl=self.rtl)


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

    def run(self, directory: Path) -> dict[str, Path]:
        return self._write_stub_outputs(directory, netlist=self.netlist, scan_tcl=self.scan_tcl)


STAGES = (SynthesisStage, RouteStage)
