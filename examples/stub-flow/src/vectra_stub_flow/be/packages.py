"""Published results of synthesis and physical implementation."""

from pathlib import Path

from vectra.api.runtime import Artifact, Package


class BackendOutput:
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(Package):
    schema_version = "3.0"
    netlist = Artifact()


class BackendResultPackage(Package):
    schema_version = "2.1"
    gds = Artifact()
    liberty = Artifact()
    lef = Artifact()
    routed_netlist = Artifact(BackendOutput.ROUTED_NETLIST)

    @property
    def atpg_simulation_data(self) -> Path | None:
        role = BackendOutput.ATPG_SIMULATION_DATA
        return self.file(role) if self.has_output(role) else None
