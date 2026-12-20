"""Tool-specific settings for Edalize's Sim and Lint flows."""

from __future__ import annotations

import re
from importlib import import_module
from pathlib import Path

from vectra.api.errors import CatalogError, InvalidPackage
from vectra_rtl import SourceList

from . import Edam


def _check_inputs(sources: SourceList, edam: Edam, tool: str) -> None:
    try:
        backend = getattr(import_module(f"edalize.tools.{tool}"), tool.capitalize())
    except ModuleNotFoundError as error:
        raise CatalogError("Install vectra-rtl[edalize] to use this adapter") from error
    # Edalize silently skips parameters whose names match tool options.
    if hidden := edam["parameters"].keys() & backend.get_tool_options().keys():
        raise InvalidPackage(f"{tool} would ignore defines matching tool options: {sorted(hidden)}")

    # Edalize's Make runner joins prerequisites and recipe arguments without escaping.
    for paths in (sources.files, sources.incdirs, sources.vlibs):
        for path in paths:
            if not re.fullmatch(r"[\w./@+,=-]+", str(path.absolute())):
                raise InvalidPackage(
                    f"Path cannot be represented safely in Edalize Makefiles: {path}"
                )


def library_options(libraries: tuple[Path, ...], *, file_flag: str = "-v") -> list[str]:
    """Preserve library search order without expanding directories into compilation inputs."""
    options: list[str] = []
    for path in libraries:
        options.extend(("-y" if path.is_dir() else file_flag, str(path.absolute())))
    return options


def icarus(sources: SourceList, edam: Edam) -> None:
    """Configure SystemVerilog simulation with iverilog and vvp."""
    _check_inputs(sources, edam, "icarus")
    options = ["-g2012"]
    if not sources.single_unit:
        options.append("-u")
    options.extend(f"-I{path.absolute()}" for path in sources.incdirs)
    if sources.vlibs:
        options.extend(("-Y", ".sv"))
        options.extend(library_options(sources.vlibs, file_flag="-l"))
    edam["flow_options"] = {
        "tool": "icarus",
        "iverilog_options": options,
        # Header and library contents are not Make prerequisites.
        "flow_make_options": ["-B"],
    }


def verilator(sources: SourceList, edam: Edam) -> None:
    """Configure Verilator for the Edalize Lint flow."""
    if not sources.single_unit:
        raise InvalidPackage("Verilator lint does not support single_unit: false")
    _check_inputs(sources, edam, "verilator")
    options = [f"-I{path.absolute()}" for path in sources.incdirs]
    options.extend(library_options(sources.vlibs))
    edam["flow_options"] = {"tool": "verilator", "verilator_options": options}
