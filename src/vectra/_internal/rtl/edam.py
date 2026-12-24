"""Translate resolved RTL inputs into EDAM and configure a caller-selected Edalize flow."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import InvalidPackage
from .model import SourceList
from .sources.tools import CompilationOptions, XceliumOptions

Edam = dict[str, Any]
Adapter = Callable[[SourceList, Edam], None]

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


def _parameters(defines: tuple[str, ...]) -> Edam:
    parameters: Edam = {}
    for define in defines:
        name, separator, value = define.partition("=")
        if not name or "\n" in define or "\r" in define:
            raise InvalidPackage(f"Invalid EDAM definition: {define!r}")
        parameter = {
            "paramtype": "vlogdefine",
            "datatype": "str",
            "default": value if separator else "1",
        }
        if name in parameters and parameters[name] != parameter:
            raise InvalidPackage(f"EDAM requires a single value for define {name!r}")
        parameters[name] = parameter
    return parameters


def to_edam(sources: SourceList, *, top: str, adapter: Adapter | None = None) -> Edam:
    """Build fresh EDAM for one top. Adapters supply include, library and unit options."""
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", top):
        raise InvalidPackage(f"Expected a simple RTL top name, got {top!r}")
    if not sources.files:
        raise InvalidPackage(f"No compilation inputs for target {sources.target!r}")
    edam: Edam = {
        "name": f"vectra_{top}",
        "toplevel": top,
        "files": [_file(path) for path in sources.files],
        "parameters": _parameters(sources.defines),
        "flow_options": {},
    }
    if adapter is not None:
        adapter(sources, edam)
    return edam


def icarus(sources: SourceList, edam: Edam) -> None:
    """Supply options that EDAM cannot express portably across simulators."""
    if any(not re.fullmatch(r"[\w.+,=:/@-]+", value) for value in sources.defines):
        raise InvalidPackage("A define cannot be represented safely in the Icarus Makefile")
    options = ["-g2012"]
    if not CompilationOptions.for_target(sources, "icarus").single_unit:
        options.append("-u")
    options.extend(f"-I{path.absolute()}" for path in sources.incdirs)
    if sources.vlibs:
        options.extend(("-Y", ".sv"))
        for path in sources.vlibs:
            options.extend(("-y" if path.is_dir() else "-l", str(path.absolute())))
    edam["flow_options"] = {
        "tool": "icarus",
        "iverilog_options": options,
        "flow_make_options": ["-B"],
    }


def xcelium(settings: XceliumOptions, sources: SourceList, edam: Edam) -> None:
    """Keep Xcelium arguments in the adapter's xrun.f."""
    if not settings.single_unit:
        raise InvalidPackage("The Xcelium adapter requires single_unit: true")

    options = [f"+incdir+{path.absolute()}" for path in sources.incdirs]
    # Edalize quotes string parameters, changing raw Verilog macro values.
    edam["parameters"] = {}
    options.extend(f"+define+{define}" for define in sources.defines)
    for path in sources.vlibs:
        options.extend(("-y" if path.is_dir() else "-v", str(path.absolute())))
    # Edalize adds -sv automatically when at least one source is SystemVerilog.
    if all(file["file_type"] == "verilogSource" for file in edam["files"]):
        options.append("-sv")
    edam["flow_options"] = {
        "tool": "xcelium",
        "xrun_options": [*options, *settings.args],
        "flow_make_options": ["-B"],
    }
