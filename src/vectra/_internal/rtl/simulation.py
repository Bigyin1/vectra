"""Prepare or run one RTL simulation at a time."""

import json
import re
import shlex
import subprocess
from copy import deepcopy
from enum import Enum
from pathlib import Path

from ..errors import InvalidPackage
from .edam import icarus, to_edam
from .formats import file_list
from .model import SourceList


def _validate_make_inputs(sources: SourceList, folder: Path) -> None:
    for path in (*sources.files, *sources.incdirs, *sources.vlibs, folder):
        if not re.fullmatch(r"[\w./@+,=-]+", str(path.absolute())):
            raise InvalidPackage(f"Unsupported path in Edalize Makefile: {path}")
    if any(not re.fullmatch(r"[\w.+,=:/@-]+", value) for value in sources.defines):
        raise InvalidPackage("A define cannot be represented safely in the Icarus Makefile")


def run_icarus(sources: SourceList, top: str, folder: Path, *, generate_only: bool) -> None:
    try:
        from edalize.flows.sim import Sim  # type: ignore[import-untyped]
        from edalize.tools.icarus import Icarus  # type: ignore[import-untyped]
    except ImportError as error:
        raise InvalidPackage("Install vectra[edalize] for Icarus simulation") from error

    edam = to_edam(sources, top=top, adapter=icarus)
    if hidden := edam["parameters"].keys() & Icarus.get_tool_options().keys():
        raise InvalidPackage(f"Icarus would ignore defines matching tool options: {sorted(hidden)}")
    _validate_make_inputs(sources, folder)
    (folder / "edam.json").write_text(json.dumps(edam, indent=2), encoding="utf-8")
    # Edalize mutates shared defaults during configuration. Isolate each top.
    project_type = type(
        "Sim", (Sim,), {"FLOW_DEFINED_TOOL_OPTIONS": deepcopy(Sim.FLOW_DEFINED_TOOL_OPTIONS)}
    )
    try:
        project = project_type(edam, folder)
        project.configure()
        if not generate_only:
            project.build()
            project.run()
    except RuntimeError as error:
        raise InvalidPackage(f"Icarus failed for {top} in {folder}: {error}") from error


class XceliumMode(str, Enum):
    SIM = "sim"
    ELAB = "elab"
    GUI = "gui"

    @property
    def flags(self) -> tuple[str, ...]:
        return {
            self.SIM: (),
            self.ELAB: ("-elaborate",),
            self.GUI: ("-gui",),
        }[self]


def run_xcelium(
    sources: SourceList, top: str, folder: Path, *, mode: XceliumMode, generate_only: bool
) -> None:
    if not sources.single_unit:
        raise InvalidPackage("The Xcelium adapter requires single_unit: true")
    (folder / "sources.f").write_text(file_list(sources), encoding="utf-8")
    args = ["xrun", "-sv", "-top", top, "-f", "sources.f", *mode.flags]
    (folder / "run.sh").write_text(
        '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\nexec ' + shlex.join(args) + "\n",
        encoding="utf-8",
    )
    if not generate_only:
        try:
            subprocess.run(args, cwd=folder, check=True)  # noqa: S603
        except (OSError, subprocess.CalledProcessError) as error:
            raise InvalidPackage(
                f"Xcelium {mode.value} failed for {top} in {folder}: {error}"
            ) from error
