"""Published results of synthesis and physical implementation."""

from pathlib import Path

from vectra.api.runtime import Artifact, Package

ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(Package):
    schema_id = "stub.netlist"
    schema_version = "3.0"
    netlist = Artifact()


class BackendResultPackage(Package):
    schema_id = "stub.layout"
    schema_version = "2.1"
    gds = Artifact()
    liberty = Artifact()
    lef = Artifact()
    routed_netlist = Artifact("routed-netlist")

    @property
    def atpg_simulation_data(self) -> Path | None:
        role = ATPG_SIMULATION_DATA
        return self.file(role) if self.has_output(role) else None
