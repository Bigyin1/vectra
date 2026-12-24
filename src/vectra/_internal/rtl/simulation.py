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
from .edam import Edam, icarus, to_edam, xcelium
from .model import SourceList
from .sources.tools import XceliumOptions


class XceliumMode(str, Enum):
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


def _configure_xcelium(project: Any, mode: XceliumMode, run_args: tuple[str, ...]) -> None:
    # Edalize adds this for per-file defines. Vectra uses only global defines
    # in xrun.f, and some Xcelium releases reject the option.
    flag = "-enable_cmdline_define_redefinition"
    for rule in project.commands.commands:
        for argv in rule.commands:
            if argv[:2] == ["xrun", "-elaborate"] and flag in argv:
                argv.remove(flag)

    # Edalize normally runs the snapshot outside Make. Include that step in
    # the generated project so make also reproduces --generate-only runs.
    if mode != XceliumMode.ELAB:
        cmd, args, _ = project.flow.get_node("xcelium").inst.run()
        if mode == XceliumMode.GUI:
            args.append("-gui")
        # Edalize joins these arguments verbatim in a Makefile recipe.
        args.extend(shlex.quote(arg).replace("$", "$$") for arg in run_args)
        project.commands.add([cmd, *args], [mode.value], [project.commands.default_target])
        project.commands.set_default_target(mode.value)
    # Edalize 0.6.8 prints the raw xrun.f options during configuration.
    with redirect_stdout(StringIO()):
        project.configure()


def run_simulation(
    sources: SourceList, top: str, folder: Path, *, mode: XceliumMode | None, generate_only: bool
) -> None:
    _validate_make_inputs(sources, folder)
    try:
        if mode:
            settings = XceliumOptions.for_target(sources, "xcelium")
            edam = to_edam(sources, top=top, adapter=partial(xcelium, settings))
            project = _project(edam, folder)
            _configure_xcelium(project, mode, settings.run_args)
        else:
            project = _project(to_edam(sources, top=top, adapter=icarus), folder)
            project.configure()
        if generate_only:
            return
        with redirect_stdout(sys.stderr):
            project.build()
            if mode is None:
                project.run()
    except RuntimeError as error:
        tool = f"Xcelium {mode.value}" if mode else "Icarus"
        raise InvalidPackage(f"{tool} failed for {top} in {folder}: {error}") from error
