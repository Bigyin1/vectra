"""Published results of synthesis and physical implementation."""

from vectra.api.errors import Conflict
from vectra.api.runtime import Artifact, Metadata, Package

from ..components.packages import PhysicalLayout


class BackendOutput:
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(Package):
    schema_version = "2.0"
    netlist = Artifact()
    requires_scan_tcl = Metadata(bool)


class BackendResultPackage(Package, PhysicalLayout):
    schema_version = "2.0"
    gds = Artifact()
    liberty = Artifact()
    lef = Artifact()
    routed_netlist = Artifact(BackendOutput.ROUTED_NETLIST)


class BackendResultPackageWithScan(BackendResultPackage):
    schema_version = "2.0"
    atpg_simulation_data = Artifact(BackendOutput.ATPG_SIMULATION_DATA)


def require_scan(package: object) -> None:
    if isinstance(package, NetlistPackage) and not package.requires_scan_tcl:
        raise Conflict(f"{package.ref} has requires_scan_tcl=false. Use pnr without Scan Tcl")
