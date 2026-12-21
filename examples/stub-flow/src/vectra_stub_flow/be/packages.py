"""Published results of synthesis and physical implementation."""

from pathlib import Path

from vectra.api.runtime import Artifact, Interface

from ..components.packages import PhysicalPackage

ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(Interface):
    id = "stub.netlist"
    version = "3.0"
    netlist = Artifact()


class RoutedDesign(Interface):
    id = "stub.layout"
    version = "2.1"
    optional_roles = (ATPG_SIMULATION_DATA,)
    routed_netlist = Artifact("routed-netlist")


class BackendResultPackage(PhysicalPackage):
    design = RoutedDesign.bind()

    @property
    def routed_netlist(self) -> Path:
        return self.design.routed_netlist

    @property
    def atpg_simulation_data(self) -> Path | None:
        role = ATPG_SIMULATION_DATA
        return self.file(role) if self.has_output(role) else None
