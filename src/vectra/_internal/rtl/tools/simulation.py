"""Prepare and run one Edalize simulation at a time."""

import logging
import re
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from time import perf_counter
from typing import Any

from ...errors import InvalidPackage
from ..model import SourceList
from ..sources.tool_options import SimulationOptions
from . import vcs, verilator, xcelium
from .edam import BUILD_STAMP, Simulation, SimulationMode
from .runner import run_command

log = logging.getLogger(__name__)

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
    no_build: bool = False,
) -> None:
    if mode not in tool.modes:
        raise InvalidPackage(f"{tool.label} does not support {mode.value}")
    _validate_make_inputs(sources, folder)
    settings = SimulationOptions.for_target(sources, tool.key)
    if not settings.single_unit:
        raise InvalidPackage(f"The {tool.label} adapter requires single_unit: true")
    if no_build and not (folder / BUILD_STAMP).is_file():
        raise InvalidPackage(
            f"No successful build for {top} in {folder}. Run without --no-build first."
        )
    try:
        log.info("Preparing %s %s for %s in %s", tool.label, mode.value, top, folder)
        start = perf_counter()
        project = tool.configure(Simulation(sources, top, mode, settings), folder)
        log.info("Generated simulation project in %.2f s", perf_counter() - start)
        if generate_only:
            return

        command, options = project.build_runner.get_build_command()
        target = f"{mode.value}-only" if no_build else mode.value
        log.info("Running %s %s", command, target)
        start = perf_counter()
        run_command([command, *options, target], folder)
        log.info("Finished %s %s in %.2f s", tool.label, mode.value, perf_counter() - start)
    except (RuntimeError, OSError) as error:
        raise InvalidPackage(
            f"{tool.label} {mode.value} failed for {top} in {folder}: {error}"
        ) from error
