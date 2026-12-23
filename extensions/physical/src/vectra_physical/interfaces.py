"""Versioned physical data contracts and local compositions."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from vectra.api.runtime import Artifact, Interface, Package


class PhysicalLayout(Interface):
    id = "vectra.physical.layout"
    version = "1.0"
    lef = Artifact()
    gds = Artifact()


class TimingModels(Interface):
    id = "vectra.timing"
    version = "1.0"
    liberty = Artifact()

    @property
    def corner(self) -> str | None:
        data = self.payload
        value = data.get("corner") if isinstance(data, Mapping) else None
        return value if isinstance(value, str) else None


class PhysicalData(Package):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (
        TimingModels,
        PhysicalLayout,
    )

    @property
    def liberty(self) -> Path:
        return self.interface(TimingModels).liberty

    @property
    def lef(self) -> Path:
        return self.interface(PhysicalLayout).lef

    @property
    def gds(self) -> Path:
        return self.interface(PhysicalLayout).gds


ATPG_SIMULATION_DATA = "atpg-simulation-data"


class Netlist(Interface):
    id = "vectra.physical.netlist"
    version = "3.0"
    netlist = Artifact()


class RoutedDesign(Interface):
    id = "vectra.physical.routed-design"
    version = "2.1"
    optional_roles = (ATPG_SIMULATION_DATA,)
    routed_netlist = Artifact("routed-netlist")


class PnRResult(PhysicalData):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (RoutedDesign,)

    @property
    def design(self) -> RoutedDesign:
        return self.interface(RoutedDesign)

    @property
    def routed_netlist(self) -> Path:
        return self.design.routed_netlist

    @property
    def atpg_simulation_data(self) -> Path | None:
        role = ATPG_SIMULATION_DATA
        design = self.design
        return design.file(role) if design.has_output(role) else None
