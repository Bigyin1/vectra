"""Published results of synthesis and physical implementation."""

from pathlib import Path
from typing import TypeAlias

from vectra.api.runtime import OutputKind, StagePackage

from ..components.packages import CompiledMemoryPackage
from ..hard_macro.stages import Stage


class BackendOutput(OutputKind):
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(StagePackage):
    schema_version = "1.0"
    stage = Stage.SYNTH
    required_outputs = frozenset({BackendOutput.NETLIST})

    @property
    def netlist(self) -> Path:
        return self.file(BackendOutput.NETLIST)


class BackendResultPackage(StagePackage):
    schema_version = "1.0"
    stage = Stage.ROUTE
    required_outputs = frozenset(
        {
            BackendOutput.GDS,
            BackendOutput.LIBERTY,
            BackendOutput.LEF,
            BackendOutput.ROUTED_NETLIST,
            BackendOutput.ATPG_SIMULATION_DATA,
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

    @property
    def atpg_simulation_data(self) -> Path:
        """Backend handoff data for ATPG vector simulation."""
        return self.file(BackendOutput.ATPG_SIMULATION_DATA)


MacroLayout: TypeAlias = BackendResultPackage | CompiledMemoryPackage
