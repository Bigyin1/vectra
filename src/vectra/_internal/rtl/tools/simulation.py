"""Prepare and run one Edalize simulation at a time."""

import re
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from enum import Enum
from pathlib import Path
from typing import Any

from ...errors import InvalidPackage
from ..model import SourceList
from ..sources.tool_options import SimulationOptions
from . import vcs, verilator, xcelium
from .edam import Simulation, SimulationMode

Configure = Callable[[Simulation, Path], Any]


class Simulator(Enum):
    XCELIUM = ("Xcelium", "cadence", xcelium.configure)
    VCS = ("VCS", "synopsys", vcs.configure)
    VERILATOR = ("Verilator", "verilator", verilator.configure, (SimulationMode.SIM,))

    def __init__(
        self,
        label: str,
        vendor: str,
        configure: Configure,
        modes: tuple[SimulationMode, ...] = tuple(SimulationMode),
    ) -> None:
        self.label = label
        self.key = label.lower()
        self.vendor = vendor
        self.configure = configure
        self.modes = modes


def _validate_make_inputs(sources: SourceList, folder: Path) -> None:
    for path in (*sources.files, *sources.incdirs, *sources.vlibs, folder):
        if not re.fullmatch(r"[\w./@+,=-]+", str(path.absolute())):
            raise InvalidPackage(f"Unsupported path in Edalize Makefile: {path}")


def run_simulation(  # noqa: PLR0913 - explicit simulator and execution settings.
    sources: SourceList,
    top: str,
    folder: Path,
    *,
    tool: Simulator,
    mode: SimulationMode = SimulationMode.SIM,
    generate_only: bool,
) -> None:
    if mode not in tool.modes:
        raise InvalidPackage(f"{tool.label} does not support {mode.value}")
    _validate_make_inputs(sources, folder)
    settings = SimulationOptions.for_target(sources, tool.key)
    if not settings.single_unit:
        raise InvalidPackage(f"The {tool.label} adapter requires single_unit: true")
    try:
        project = tool.configure(Simulation(sources, top, mode, settings), folder)
        if generate_only:
            return
        with redirect_stdout(sys.stderr):
            project.build()
    except RuntimeError as error:
        raise InvalidPackage(
            f"{tool.label} {mode.value} failed for {top} in {folder}: {error}"
        ) from error
