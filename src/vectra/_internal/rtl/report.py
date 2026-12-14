"""Render the resolved RTL source list for inspection."""

from __future__ import annotations

from dataclasses import asdict
from functools import partial
from itertools import groupby
from pathlib import Path
from textwrap import indent

import yaml  # type: ignore[import-untyped]

from ...api.rtl import SourceList

dump_yaml = partial(
    yaml.dump,
    Dumper=getattr(yaml, "CSafeDumper", yaml.SafeDumper),
    sort_keys=False,
    allow_unicode=True,
)

_FILE_SECTIONS = {
    ".svh": "SystemVerilog headers (.svh)",
    ".vh": "Verilog headers (.vh)",
    ".sv": "SystemVerilog sources (.sv)",
    ".v": "Verilog sources (.v)",
}


def target_overrides(sources: SourceList) -> dict[str, object]:
    """Record only requests overridden by an explicit root target."""
    if not sources._target_overrides:
        return {}
    return {"target_overrides": [asdict(item) for item in sources._target_overrides]}


def source_list_yaml(sources: SourceList) -> str:
    """Show file types in comments and keep the original compiler order."""
    config: dict[str, object] = {
        "target": sources.target,
        **target_overrides(sources),
        "context": dict(sources.context),
        "tops": list(sources.tops),
        "defines": list(sources.defines),
        "incdirs": [str(path) for path in sources.incdirs],
        "vlibs": [str(path) for path in sources.vlibs],
        "single_unit": sources.single_unit,
        "timescale": sources.timescale,
        "tool_cwd": str(sources.tool_cwd) if sources.tool_cwd else None,
    }
    if sources._has_encrypted_inputs:
        config["encrypted_files"] = list(map(str, sources.encrypted_files))
        config["encrypted_vlibs"] = list(map(str, sources.encrypted_vlibs))
    if sources._has_blackbox_inputs:
        config["blackbox_files"] = list(map(str, sources.blackbox_files))
        config["blackbox_vlibs"] = list(map(str, sources.blackbox_vlibs))
    options: str = dump_yaml(config)
    if not sources.files:
        return options + "files: []\n"

    package_files = set(sources.package_files)
    blocks = [options, "files:\n"]
    for section, files in groupby(
        sources.files, key=lambda path: _file_section(path, package_files)
    ):
        items = dump_yaml([str(path) for path in files])
        blocks.extend((f"  # {section}\n", indent(items, "  ")))
    return "".join(blocks)


def _file_section(path: Path, package_files: set[Path]) -> str:
    if path in package_files:
        return "SystemVerilog package files"
    return _FILE_SECTIONS.get(path.suffix.lower(), "Other sources")
