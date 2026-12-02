"""Published results of synthesis and physical implementation."""

from pathlib import Path
from typing import TypeAlias

from vectra.api.records import ComponentKind, Record

from ..packages import CompiledMemoryPackage, OutputKind, StageName, ToolPackage


class BackendOutput(OutputKind):
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(ToolPackage):
    stage = StageName.SYNTH
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def netlist(self) -> Path:
        return self._file(BackendOutput.NETLIST)


class BackendResultPackage(ToolPackage):
    stage = StageName.ROUTE
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def gds(self) -> Path:
        return self._file(BackendOutput.GDS)

    @property
    def liberty(self) -> Path:
        return self._file(BackendOutput.LIBERTY)

    @property
    def lef(self) -> Path:
        return self._file(BackendOutput.LEF)

    @property
    def routed_netlist(self) -> Path:
        return self._file(BackendOutput.ROUTED_NETLIST)

    @property
    def atpg_simulation_data(self) -> Path:
        """Backend handoff data for ATPG vector simulation."""
        return self._file(BackendOutput.ATPG_SIMULATION_DATA)


MacroLayout: TypeAlias = BackendResultPackage | CompiledMemoryPackage


def macro_layout(record: Record) -> MacroLayout:
    """Access a macro's physical files from its resolved result package."""
    if record.component_kind is ComponentKind.COMPILED_MEMORY:
        return CompiledMemoryPackage(record)
    return BackendResultPackage(record)
