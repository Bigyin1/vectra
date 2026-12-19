"""Published results of synthesis and physical implementation."""

from pathlib import Path
from typing import TypeAlias

from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.runtime import OutputKind, StagePackage

from ..components.packages import CompiledMemoryPackage


class BackendOutput(OutputKind):
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(StagePackage):
    schema_version = "2.0"
    required_outputs = frozenset({BackendOutput.NETLIST})

    @property
    def requires_scan_tcl(self) -> bool:
        value = self.metadata.get("requires_scan_tcl")
        if not isinstance(value, bool):
            raise InvalidPackage(f"Expected boolean requires_scan_tcl for {self.ref}")
        return value

    @property
    def netlist(self) -> Path:
        return self.file(BackendOutput.NETLIST)


class BackendResultPackage(StagePackage):
    schema_version = "2.0"
    required_outputs = frozenset(
        {
            BackendOutput.GDS,
            BackendOutput.LIBERTY,
            BackendOutput.LEF,
            BackendOutput.ROUTED_NETLIST,
        }
    )

    @property
    def gds(self) -> Path:
        return self.file(BackendOutput.GDS)

    @property
    def liberty(self) -> Path:
        return self.file(BackendOutput.LIBERTY)

    @property
    def lef(self) -> Path:
        return self.file(BackendOutput.LEF)

    @property
    def routed_netlist(self) -> Path:
        return self.file(BackendOutput.ROUTED_NETLIST)


class BackendResultPackageWithScan(BackendResultPackage):
    schema_version = "2.0"
    required_outputs = BackendResultPackage.required_outputs | {BackendOutput.ATPG_SIMULATION_DATA}

    @property
    def atpg_simulation_data(self) -> Path:
        """Backend handoff data for ATPG vector simulation."""
        return self.file(BackendOutput.ATPG_SIMULATION_DATA)


MacroLayout: TypeAlias = BackendResultPackage | CompiledMemoryPackage


def require_scan(package: StagePackage) -> None:
    if isinstance(package, NetlistPackage) and not package.requires_scan_tcl:
        raise Conflict(f"{package.ref} has requires_scan_tcl=false. Use pnr without Scan Tcl")
