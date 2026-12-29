"""Translate resolved RTL inputs into EDAM and configure a caller-selected Edalize flow."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from ...errors import InvalidPackage
from ..model import HookPhase, SourceList
from ..sources.tool_options import SimulationOptions

Edam = dict[str, Any]
BUILD_STAMP = ".vectra-elab"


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


def _file_type(path: Path, types: Mapping[Path, str]) -> str:
    try:
        return types.get(path) or _FILE_TYPES[path.suffix.lower()]
    except KeyError as error:
        raise InvalidPackage(f"Unsupported EDAM source file: {path}") from error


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
    edam: Edam = {
        "name": f"vectra_{top}",
        "toplevel": top,
        "files": [
            {"name": str(path.absolute()), "file_type": _file_type(path, sources.file_types)}
            for path in sources.files
        ],
        "parameters": {},
        "flow_options": {},
    }
    if sources.hooks:
        edam["hooks"] = {
            phase: [asdict(hook) for hook in scripts] for phase, scripts in sources.hooks.items()
        }
    return edam


def _quote(arg: str) -> str:
    """Protect one literal argument from both Make and the recipe shell."""
    return shlex.quote(arg).replace("$", "$$")


def make_run_options(args: tuple[str, ...]) -> list[str]:
    """Append literal arguments for this invocation without changing the saved project."""
    if not args:
        return []
    return ["VECTRA_RUN_OPTIONS=" + " ".join(map(_quote, args))]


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
        if sv_flag and all(
            _file_type(path, self.sources.file_types) == "verilogSource"
            for path in self.sources.files
        ):
            options.append(sv_flag)
        return [*options, *extra, *self.settings.build_options]

    def _hooks(self, phase: HookPhase) -> list[list[str]]:
        commands = []
        for hook in self.sources.hooks.get(phase, ()):
            env = [_quote(f"{key}={value}") for key, value in hook.env.items()]
            commands.append(["env", *env, *map(_quote, hook.cmd)])
        return commands

    def create_project(self, folder: Path, tool: str, **options: object) -> Any:
        try:
            from edalize.flows.sim import Sim  # type: ignore[import-untyped]
        except ImportError as error:
            raise InvalidPackage("Install vectra[edalize] for simulation") from error

        edam = to_edam(self.sources, top=self.top)
        edam["flow_options"] = {"tool": tool, "flow_make_options": ["-B"], **options}
        path = folder / "edam.json"
        data = json.dumps(edam, indent=2).encode()
        # A setup-only refresh can select a different design in the same folder.
        if not path.is_file() or path.read_bytes() != data:
            (folder / BUILD_STAMP).unlink(missing_ok=True)
            path.write_bytes(data)
        # Edalize 0.6.8 drops hook environments and only wraps its own run target.
        # Attach them once to Vectra's build and replay commands instead.
        edam.pop("hooks", None)
        return Sim(edam, folder)

    def add_targets(self, project: Any, tool: str) -> None:
        """Expose the same build and run steps to the CLI and standalone Make."""
        commands = project.commands
        commands.add([["rm", "-f", BUILD_STAMP], *self._hooks("pre_build")], ["pre_build"], [])
        commands.add(
            [*self._hooks("post_build"), ["touch", BUILD_STAMP]],
            ["elab"],
            [commands.default_target],
        )
        argv = self._run_command(project, tool)
        defaults = [_quote(arg) for arg in self.settings.run_options]
        modes = ["sim"] if tool == "verilator" else ["sim", "gui"]
        phony = ["elab", "pre_build"]
        for mode in modes:
            flags = ["-gui"] if mode == "gui" and "-gui" not in defaults else []
            targets = [mode, f"{mode}-only"]
            phony.extend(targets)
            run_cmd = [*argv, *flags, *defaults, "$(VECTRA_RUN_OPTIONS)"]
            commands.add([*self._hooks("pre_run"), run_cmd, *self._hooks("post_run")], targets, [])
            commands.add([], [mode], ["elab"])
            commands.add([], [f"{mode}-only"], [BUILD_STAMP])
        commands.add([], [".PHONY"], phony)
        commands.set_default_target(self.mode.value)

    @staticmethod
    def _run_command(project: Any, tool: str) -> list[str]:
        if tool == "vcs":
            # The VCS adapter's run() invokes make recursively. Reuse its simv rule.
            return next(
                list(rule.commands[0])
                for rule in project.commands.commands
                if rule.targets == ["run"] and rule.commands[0]
            )
        cmd, defaults, _ = project.flow.get_node(tool).inst.run()
        return [cmd, *defaults]
