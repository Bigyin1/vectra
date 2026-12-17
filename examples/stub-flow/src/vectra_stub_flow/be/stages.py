"""Stub stages for synthesis and physical implementation."""

from collections.abc import Mapping
from functools import cached_property
from pathlib import Path

from vectra.api.records import JSON
from vectra.api.runtime import OutputKind, StageContext
from vectra.api.stages import StagePins

from ..dft.packages import DftRtlPackage, ScanTclPackage
from ..physical import PhysicalInputs
from ..runtime import tcl_scripts, write_stub_outputs
from .packages import BackendOutput, BackendResultPackage, NetlistPackage


class SynthesisStage(StageContext):
    """Synthesize DFT-ready RTL into a netlist."""

    parents = (DftRtlPackage,)
    result = NetlistPackage

    @cached_property
    def physical_inputs(self) -> PhysicalInputs:
        return PhysicalInputs.resolve(self)

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self.physical_inputs.selected_stages

    def input_metadata(self) -> dict[str, JSON]:
        physical = self.physical_inputs
        return physical.summary(physical.liberty, physical.lef)

    @property
    def rtl(self) -> Path:
        return self.upstream_package(DftRtlPackage).rtl

    def run(self, directory: Path) -> dict[OutputKind, Path]:
        outputs: dict[OutputKind, Path] = {
            BackendOutput.NETLIST: directory / "synthesis" / "netlist.v"
        }
        physical = self.physical_inputs
        return write_stub_outputs(
            self,
            outputs,
            rtl=self.rtl,
            liberty=physical.liberty,
            lef=physical.lef,
            backend_scripts=tcl_scripts(self),
        )


class RouteStage(StageContext):
    """Produce layout and a routed netlist from synthesis and scan Tcl."""

    parents = (NetlistPackage, ScanTclPackage)
    result = BackendResultPackage

    @cached_property
    def physical_inputs(self) -> PhysicalInputs:
        return PhysicalInputs.resolve(self)

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self.physical_inputs.selected_stages

    def input_metadata(self) -> dict[str, JSON]:
        physical = self.physical_inputs
        return physical.summary(physical.liberty, physical.lef, physical.gds)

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
        physical = self.physical_inputs
        return write_stub_outputs(
            self,
            outputs,
            netlist=self.netlist,
            scan_tcl=self.scan_tcl,
            liberty=physical.liberty,
            lef=physical.lef,
            gds=physical.gds,
            backend_scripts=tcl_scripts(self),
        )
