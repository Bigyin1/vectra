"""Prepare and run one Edalize simulation at a time."""

import logging
import re
from collections.abc import Callable, Iterator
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
) -> None:
    if mode not in tool.modes:
        raise InvalidPackage(f"{tool.label} does not support {mode.value}")
    _validate_make_inputs(sources, folder)
    settings = SimulationOptions.for_target(sources, tool.key)
    if not settings.single_unit:
        raise InvalidPackage(f"The {tool.label} adapter requires single_unit: true")
    try:
        log.info("Preparing %s %s for %s in %s", tool.label, mode.value, top, folder)
        start = perf_counter()
        project = tool.configure(Simulation(sources, top, mode, settings), folder)
        log.info("Generated simulation project in %.2f s", perf_counter() - start)
    except (RuntimeError, OSError) as error:
        raise InvalidPackage(
            f"Cannot prepare {tool.label} for {top} in {folder}: {error}"
        ) from error
    if not generate_only:
        command, options = project.build_runner.get_build_command()
        _execute([command, *options, mode.value], folder, f"{tool.label} {mode.value}", top)


def run_prepared(folders: list[Path], tool: Simulator, mode: SimulationMode) -> Iterator[Path]:
    """Check all requested builds before starting the first simulation."""
    for folder in folders:
        if not (folder / "Makefile").is_file() or not (folder / BUILD_STAMP).is_file():
            raise InvalidPackage(f"No successful build in {folder}. Run without --no-build first.")
    for folder in folders:
        _execute(["make", f"{mode.value}-only"], folder, f"{tool.label} {mode.value}", folder.name)
        yield folder


def _execute(command: list[str], folder: Path, label: str, top: str) -> None:
    log.info("Running %s in %s", " ".join(command), folder)
    start = perf_counter()
    try:
        run_command(command, folder)
    except (RuntimeError, OSError) as error:
        raise InvalidPackage(f"{label} failed for {top} in {folder}: {error}") from error
    log.info("Finished %s in %.2f s", label, perf_counter() - start)
