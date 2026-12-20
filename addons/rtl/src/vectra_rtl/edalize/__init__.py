"""Translate resolved RTL inputs into EDAM and configure a caller-selected Edalize flow."""

from __future__ import annotations

import re
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any, Protocol, TypeVar

from vectra.api.errors import InvalidPackage
from vectra_rtl import SourceList

Edam = dict[str, Any]
Adapter = Callable[[SourceList, Edam], None]

_FILE_TYPES = {
    ".sv": "systemVerilogSource",
    ".svh": "systemVerilogSource",
    ".v": "verilogSource",
    ".vh": "verilogSource",
}


class _Configurable(Protocol):
    def __init__(self, edam: Edam, work_root: Path) -> None: ...
    def configure(self) -> None: ...


_Flow = TypeVar("_Flow", bound=_Configurable)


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


def prepare(flow: type[_Flow], edam: Edam, *, work_dir: Path) -> _Flow:
    """Configure a native Edalize flow without building or running it."""
    directory = work_dir.expanduser().absolute()
    directory.mkdir(parents=True, exist_ok=True)
    # Edalize 0.6.8 merges options into both EDAM and class-level defaults.
    # Isolate mutable defaults per invocation without patching a shared class.
    defaults = getattr(flow, "FLOW_DEFINED_TOOL_OPTIONS", None)
    if defaults:
        flow = type(flow.__name__, (flow,), {"FLOW_DEFINED_TOOL_OPTIONS": deepcopy(defaults)})
    project = flow(deepcopy(edam), directory)
    project.configure()
    return project


__all__ = ["Adapter", "Edam", "prepare", "to_edam"]
