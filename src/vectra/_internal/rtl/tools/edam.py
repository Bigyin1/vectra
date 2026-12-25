"""Translate resolved RTL inputs into EDAM and configure a caller-selected Edalize flow."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from ...errors import InvalidPackage
from ..model import SourceList
from ..sources.tool_options import SimulationOptions

Edam = dict[str, Any]


class SimulationMode(str, Enum):
    SIM = "sim"
    ELAB = "elab"
    GUI = "gui"


_FILE_TYPES = {
    ".sv": "systemVerilogSource",
    ".svh": "systemVerilogSource",
    ".v": "verilogSource",
    ".vh": "verilogSource",
}


def _file(path: Path) -> dict[str, str]:
    try:
        file_type = _FILE_TYPES[path.suffix]
    except KeyError as error:
        raise InvalidPackage(f"Unsupported EDAM source file: {path}") from error
    return {"name": str(path.absolute()), "file_type": file_type}


def _check_defines(defines: tuple[str, ...]) -> None:
    values: dict[str, str] = {}
    for define in defines:
        name, separator, value = define.partition("=")
        if not name or "\n" in define or "\r" in define:
            raise InvalidPackage(f"Invalid EDAM definition: {define!r}")
        expected = value if separator else "1"
        if values.setdefault(name, expected) != expected:
            raise InvalidPackage(f"EDAM requires a single value for define {name!r}")


def to_edam(sources: SourceList, *, top: str) -> Edam:
    """Build fresh EDAM for one top. Adapters supply include, library and unit options."""
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", top):
        raise InvalidPackage(f"Expected a simple RTL top name, got {top!r}")
    if not sources.files:
        raise InvalidPackage(f"No compilation inputs for target {sources.target!r}")
    _check_defines(sources.defines)
    return {
        "name": f"vectra_{top}",
        "toplevel": top,
        "files": [_file(path) for path in sources.files],
        "parameters": {},
        "flow_options": {},
    }


@dataclass(frozen=True)
class Simulation:
    """Inputs and tool settings for one Edalize project."""

    sources: SourceList
    top: str
    mode: SimulationMode
    settings: SimulationOptions

    def compile_options(
        self, sv_flag: str | None = None, *, extra: tuple[str, ...] = ()
    ) -> list[str]:
        options = [f"+incdir+{path.absolute()}" for path in self.sources.incdirs]
        # Edalize quotes string parameters, changing raw Verilog macro values.
        options.extend(f"+define+{define}" for define in self.sources.defines)
        for path in self.sources.vlibs:
            options.extend(("-y" if path.is_dir() else "-v", str(path.absolute())))
        # Edalize already adds the language flag for SystemVerilog sources.
        if sv_flag and all(path.suffix in {".v", ".vh"} for path in self.sources.files):
            options.append(sv_flag)
        return [*options, *extra, *self.settings.args]

    def run_options(self) -> list[str]:
        """Quote arguments for the Make recipe and its shell."""
        if self.mode is SimulationMode.ELAB:
            return []
        args = ["-gui"] if self.mode is SimulationMode.GUI else []
        args.extend(shlex.quote(arg).replace("$", "$$") for arg in self.settings.run_args)
        return args

    def create_project(self, folder: Path, tool: str, **options: object) -> Any:
        try:
            from edalize.flows.sim import Sim  # type: ignore[import-untyped]
        except ImportError as error:
            raise InvalidPackage("Install vectra[edalize] for simulation") from error

        edam = to_edam(self.sources, top=self.top)
        edam["flow_options"] = {"tool": tool, "flow_make_options": ["-B"], **options}
        (folder / "edam.json").write_text(json.dumps(edam, indent=2), encoding="utf-8")
        return Sim(edam, folder)

    def add_run_target(self, project: Any, tool: str) -> None:
        """Make the default target reproduce a complete simulation outside Vectra."""
        cmd, defaults, _ = project.flow.get_node(tool).inst.run()
        project.commands.add(
            [cmd, *defaults, *self.run_options()],
            [self.mode.value],
            [project.commands.default_target],
        )
        project.commands.set_default_target(self.mode.value)
