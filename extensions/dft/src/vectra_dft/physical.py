"""Inputs for vector simulation after physical implementation."""

from dataclasses import dataclass
from pathlib import Path

from vectra_physical import ATPG_SIMULATION_DATA, RoutedDesign

from vectra.api.errors import InvalidPackage


@dataclass(frozen=True)
class SimulationInputs:
    """Read both artifacts from the same routed-design interface on demand."""

    layout: RoutedDesign

    @property
    def routed_netlist(self) -> Path:
        return self.layout.routed_netlist

    @property
    def atpg_data(self) -> Path:
        return self.layout.file(ATPG_SIMULATION_DATA)


def simulation_inputs(layout: RoutedDesign) -> SimulationInputs:
    """Check optional ATPG data in metadata before downloading the design."""
    if not layout.has_output(ATPG_SIMULATION_DATA):
        raise InvalidPackage(
            f"{layout.ref} lacks ATPG simulation data. "
            f"Select a routed design with the {ATPG_SIMULATION_DATA!r} artifact."
        )
    return SimulationInputs(layout)
