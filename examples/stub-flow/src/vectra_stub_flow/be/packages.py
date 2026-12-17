"""Published results of synthesis and physical implementation."""

from collections.abc import Mapping
from pathlib import Path
from typing import TypeAlias

from vectra.api.catalog import Catalog
from vectra.api.records import ComponentKind, Ref
from vectra.api.rtl import MacroInput
from vectra.api.runtime import OutputKind, StagePackage
from vectra.api.stages import StagePins

from ..hard_macro import Stage
from ..packages import CompiledMemoryPackage


class BackendOutput(OutputKind):
    """File roles in the BE results."""

    NETLIST = "netlist"
    GDS = "gds"
    LIBERTY = "liberty"
    LEF = "lef"
    ROUTED_NETLIST = "routed-netlist"
    ATPG_SIMULATION_DATA = "atpg-simulation-data"


class NetlistPackage(StagePackage):
    stage = Stage.SYNTH
    required_outputs = frozenset({BackendOutput.NETLIST})

    @property
    def netlist(self) -> Path:
        return self.file(BackendOutput.NETLIST)


class BackendResultPackage(StagePackage):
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


def macro_layouts(
    catalog: Catalog, macros: Mapping[Ref, MacroInput], lock: Mapping[str, StagePins]
) -> tuple[MacroLayout, ...]:
    """Collect layouts from the chosen branch or directly from compiled memories."""
    layouts: list[MacroLayout] = []
    for primary, item in macros.items():
        if item.kind is ComponentKind.COMPILED_MEMORY:
            layouts.append(CompiledMemoryPackage(catalog.get_result(primary, primary)))
        else:
            selection = lock[primary.package_name]
            layouts.append(BackendResultPackage(selection.result(catalog, Stage.ROUTE)))
    return tuple(layouts)
