"""Published results of synthesis and physical implementation."""

from pathlib import Path
from typing import TypeAlias

from vectra.api.catalog import Catalog
from vectra.api.records import ComponentKind, Ref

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
    required_outputs = frozenset({BackendOutput.NETLIST})
    team = stage.team
    artifact_type = stage.artifact_type

    @property
    def netlist(self) -> Path:
        return self._file(BackendOutput.NETLIST)


class BackendResultPackage(ToolPackage):
    stage = StageName.ROUTE
    required_outputs = frozenset(
        {
            BackendOutput.GDS,
            BackendOutput.LIBERTY,
            BackendOutput.LEF,
            BackendOutput.ROUTED_NETLIST,
            BackendOutput.ATPG_SIMULATION_DATA,
        }
    )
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


def macro_layouts(catalog: Catalog, macros: tuple[Ref, ...]) -> tuple[MacroLayout, ...]:
    """Get each macro's physical package using this flow's stage coordinates."""
    layouts: list[MacroLayout] = []
    for primary in macros:
        if catalog.info(primary).component_kind is ComponentKind.COMPILED_MEMORY:
            layouts.append(CompiledMemoryPackage(catalog.get_result(primary, primary)))
        else:
            result = StageName.ROUTE.ref(
                primary.namespace, primary.component, version=primary.version
            )
            layouts.append(BackendResultPackage(catalog.get_result(primary, result)))
    return tuple(layouts)
