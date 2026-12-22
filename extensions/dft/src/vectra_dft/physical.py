"""Inputs for vector simulation after physical implementation."""

from functools import cached_property
from pathlib import Path
from typing import ClassVar

from vectra_physical import ATPG_SIMULATION_DATA, RoutedDesign

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context


class SimulationContext(Context):
    """Require ATPG data on the routed design before downloading any files."""

    layout_group: ClassVar[str] = "layout"

    @cached_property
    def layout(self) -> RoutedDesign:
        return self.build_inputs.group(self.layout_group).one(RoutedDesign)

    def validate_inputs(self) -> None:
        if not self.layout.has_output(ATPG_SIMULATION_DATA):
            raise InvalidPackage(
                f"{self.layout.ref} lacks ATPG simulation data. "
                f"Select a routed design with the {ATPG_SIMULATION_DATA!r} artifact."
            )

    @property
    def atpg_data(self) -> Path:
        return self.layout.file(ATPG_SIMULATION_DATA)
