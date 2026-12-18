"""Stub stages for synthesis and physical implementation."""

from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.rtl import RtlTarget
from vectra.api.runtime import OutputKind

from ..common.stage import StubStage
from ..dft.packages import DftRtlPackage, ScanTclPackage
from ..hard_macro import RouteRecipe, Stage, SynthesisRecipe
from .packages import BackendOutput, NetlistPackage


class SynthesisStage(StubStage):
    """Synthesize original or DFT-ready RTL into a netlist."""

    recipe = SynthesisRecipe

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef)

    @cached_property
    def rtl(self) -> Path | tuple[Path, ...]:
        if Stage.RTL in self.upstream:
            return self.primary_sources(target=RtlTarget.SYNTH, exclude_macros=True).files
        return self.upstream_package(DftRtlPackage).rtl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {
            BackendOutput.NETLIST: directory / "synthesis" / "netlist.v"
        }
        return self.write_outputs(
            outputs,
            rtl=self.rtl,
            liberty=self.physical.liberty,
            lef=self.physical.lef,
            backend_scripts=self.tcl_scripts,
        )


class RouteStage(StubStage):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    recipe = RouteRecipe

    def input_metadata(self) -> dict[str, JSON]:
        return self.physical.summary(self.physical.liberty, self.physical.lef, self.physical.gds)

    @property
    def netlist(self) -> Path:
        return self.upstream_package(NetlistPackage).netlist

    @property
    def scan_tcl(self) -> Path:
        return self.upstream_package(ScanTclPackage).scan_tcl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        component = self.primary_ref.package_name
        outputs: dict[OutputKind, Path] = {
            BackendOutput.GDS: directory / f"{component}.gds",
            BackendOutput.LIBERTY: directory / f"{component}.lib",
            BackendOutput.LEF: directory / f"{component}.lef",
            BackendOutput.ROUTED_NETLIST: directory / "routed.v",
            BackendOutput.ATPG_SIMULATION_DATA: directory / "atpg-sim-input.json",
        }
        return self.write_outputs(
            outputs,
            netlist=self.netlist,
            scan_tcl=self.scan_tcl,
            liberty=self.physical.liberty,
            lef=self.physical.lef,
            gds=self.physical.gds,
            backend_scripts=self.tcl_scripts,
        )
