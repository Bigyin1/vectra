"""Prepare and run one Edalize simulation at a time."""

import json
import re
import shlex
import sys
from contextlib import redirect_stdout
from enum import Enum
from functools import partial
from io import StringIO
from pathlib import Path
from typing import Any

from ..errors import InvalidPackage
from .edam import Edam, icarus, to_edam, vcs, xcelium
from .model import SourceList
from .sources.tools import SimulationOptions


class Simulator(Enum):
    XCELIUM = ("Xcelium", "cadence")
    VCS = ("VCS", "synopsys")
    ICARUS = ("Icarus", "icarus")

    def __init__(self, label: str, vendor: str) -> None:
        self.label = label
        self.key = label.lower()
        self.vendor = vendor


class SimulationMode(str, Enum):
    SIM = "sim"
    ELAB = "elab"
    GUI = "gui"


def _validate_make_inputs(sources: SourceList, folder: Path) -> None:
    for path in (*sources.files, *sources.incdirs, *sources.vlibs, folder):
        if not re.fullmatch(r"[\w./@+,=-]+", str(path.absolute())):
            raise InvalidPackage(f"Unsupported path in Edalize Makefile: {path}")


def _project(edam: Edam, folder: Path) -> Any:
    try:
        from edalize.flows.sim import Sim  # type: ignore[import-untyped]
    except ImportError as error:
        raise InvalidPackage("Install vectra[edalize] for simulation") from error

    if hidden := edam["parameters"].keys() & Sim.get_tool_options(edam["flow_options"]).keys():
        raise InvalidPackage(
            f"Edalize would ignore defines matching tool options: {sorted(hidden)}"
        )
    (folder / "edam.json").write_text(json.dumps(edam, indent=2), encoding="utf-8")
    return Sim(edam, folder)


def _configure_xcelium(project: Any, mode: SimulationMode, run_args: list[str]) -> None:
    # Edalize adds this for per-file defines. Vectra uses only global defines
    # in xrun.f, and some Xcelium releases reject the option.
    flag = "-enable_cmdline_define_redefinition"
    for rule in project.commands.commands:
        for argv in rule.commands:
            if argv[:2] == ["xrun", "-elaborate"] and flag in argv:
                argv.remove(flag)

    # Edalize normally runs the snapshot outside Make. Include that step in
    # the generated project so make also reproduces --generate-only runs.
    if mode != SimulationMode.ELAB:
        cmd, args, _ = project.flow.get_node("xcelium").inst.run()
        project.commands.add(
            [cmd, *args, *run_args], [mode.value], [project.commands.default_target]
        )
        project.commands.set_default_target(mode.value)
    # Edalize 0.6.8 prints the raw xrun.f options during configuration.
    with redirect_stdout(StringIO()):
        project.configure()


def _configure_project(
    sources: SourceList, top: str, folder: Path, *, tool: Simulator, mode: SimulationMode
) -> Any:
    if tool is Simulator.ICARUS:
        project = _project(to_edam(sources, top=top, adapter=icarus), folder)
        project.configure()
        return project

    settings = SimulationOptions.for_target(sources, tool.key)
    if not settings.single_unit:
        raise InvalidPackage(f"The {tool.label} adapter requires single_unit: true")

    gui = mode is SimulationMode.GUI
    run_args = ["-gui"] if gui else []
    if mode is not SimulationMode.ELAB:
        # Edalize joins these arguments verbatim in a Makefile recipe.
        run_args.extend(shlex.quote(arg).replace("$", "$$") for arg in settings.run_args)

    if tool is Simulator.XCELIUM:
        edam = to_edam(sources, top=top, adapter=partial(xcelium, settings))
        project = _project(edam, folder)
        _configure_xcelium(project, mode, run_args)
        return project

    edam = to_edam(sources, top=top, adapter=partial(vcs, settings, gui=gui, run_args=run_args))
    project = _project(edam, folder)
    if mode is not SimulationMode.ELAB:
        # Edalize defines run independently of the build. Make must finish simv first.
        project.commands.add([], ["run"], [project.commands.default_target])
        project.commands.set_default_target("run")
    project.configure()
    return project


def run_simulation(  # noqa: PLR0913 - explicit simulator and execution settings.
    sources: SourceList,
    top: str,
    folder: Path,
    *,
    tool: Simulator,
    mode: SimulationMode = SimulationMode.SIM,
    generate_only: bool,
) -> None:
    _validate_make_inputs(sources, folder)
    try:
        project = _configure_project(sources, top, folder, tool=tool, mode=mode)
        if generate_only:
            return
        with redirect_stdout(sys.stderr):
            project.build()
            if tool is Simulator.ICARUS:
                project.run()
    except RuntimeError as error:
        raise InvalidPackage(
            f"{tool.label} {mode.value} failed for {top} in {folder}: {error}"
        ) from error
