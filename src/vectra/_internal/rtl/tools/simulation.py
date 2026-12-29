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
from ..sources.tool_options import SIMULATOR_OPTIONS
from . import vcs, verilator, xcelium
from .edam import BUILD_STAMP, Simulation, SimulationMode, make_run_options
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
        self.options = SIMULATOR_OPTIONS[self.key]
        self.option_name = self.options.model_fields["build_options"].alias or "build_options"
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
    setup_only: bool,
    build_options: tuple[str, ...] = (),
    run_options: tuple[str, ...] = (),
) -> None:
    if mode not in tool.modes:
        raise InvalidPackage(f"{tool.label} does not support {mode.value}")
    _validate_make_inputs(sources, folder)
    settings = tool.options.for_target(sources, tool.key)
    settings.build_options += build_options
    # Preparation saves defaults for standalone Make. A live run only gets temporary extras.
    if setup_only or mode is SimulationMode.ELAB:
        settings.run_options += run_options
        run_options = ()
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
    if not setup_only:
        command, options = project.build_runner.get_build_command()
        argv = [command, *options, mode.value, *make_run_options(run_options)]
        _execute(argv, folder, f"{tool.label} {mode.value}", top)


def run_prepared(
    folders: list[Path], tool: Simulator, mode: SimulationMode, run_options: tuple[str, ...] = ()
) -> Iterator[Path]:
    """Check all requested builds before starting the first simulation."""
    for folder in folders:
        if not (folder / "Makefile").is_file() or not (folder / BUILD_STAMP).is_file():
            raise InvalidPackage(f"No successful build in {folder}. Run without --run-only first.")
    argv = ["make", f"{mode.value}-only", *make_run_options(run_options)]
    for folder in folders:
        _execute(argv, folder, f"{tool.label} {mode.value}", folder.name)
        yield folder


def _execute(command: list[str], folder: Path, label: str, top: str) -> None:
    log.info("Running %s in %s", " ".join(command), folder)
    start = perf_counter()
    try:
        run_command(command, folder)
    except (RuntimeError, OSError) as error:
        raise InvalidPackage(f"{label} failed for {top} in {folder}: {error}") from error
    log.info("Finished %s in %.2f s", label, perf_counter() - start)
