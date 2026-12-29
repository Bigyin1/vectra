"""Native RTL file lists and structured exports."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ..errors import InvalidPackage
from .model import SourceList


def _paths(paths: tuple[Path, ...]) -> list[str]:
    return [str(path.absolute()) for path in paths]


def as_yaml(sources: SourceList) -> str:
    data: dict[str, object] = {
        "target": sources.target,
        "tops": list(sources.tops),
        "tools": dict(sources.tools),
        "files": _paths(sources.files),
        "incdirs": _paths(sources.incdirs),
        "vlibs": _paths(sources.vlibs),
        "defines": list(sources.defines),
        "macros": list(map(str, sources.macros)),
    }
    if sources.file_types:
        data["file_types"] = {
            str(path.absolute()): kind for path, kind in sources.file_types.items()
        }
    return str(yaml.safe_dump(data, sort_keys=False))


def file_list(sources: SourceList) -> str:
    """One argument per line except for Verilog library flags."""
    lines = [f"+incdir+{path}" for path in _paths(sources.incdirs)]
    lines.extend(f"+define+{define}" for define in sources.defines)
    lines.extend(_paths(sources.files))
    for path in sources.vlibs:
        flag = "-y" if path.is_dir() else "-v"
        lines.append(f"{flag} {path.absolute()}")
    if any("\n" in line or "\r" in line for line in lines):
        raise InvalidPackage("A file-list argument contains a newline")
    return "".join(f"{line}\n" for line in lines)
