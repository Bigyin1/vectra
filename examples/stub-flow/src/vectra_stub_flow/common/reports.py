"""Serialize tool inputs and per-output receipts for the stub stages."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from vectra_physical import PhysicalFiles, PhysicalInputs

from vectra.api.records import JSON, Ref


def input_summary(ref: Ref, file_names: Iterable[str]) -> dict[str, JSON]:
    """Report a package reference and its file names without opening the files."""
    return {"ref": str(ref), "files": tuple(sorted(file_names))}


class StageReport:
    """Input files actually supplied to one stub tool, grouped by role."""

    def __init__(self, stage: str) -> None:
        self.stage = stage
        self.inputs: dict[str, JSON] = {}

    def add(self, name: str, value: Path | tuple[Path | str, ...] | PhysicalFiles) -> None:

        if isinstance(value, PhysicalFiles):
            self.inputs[f"macro_{name}"] = [path.name for path in value.macros]
            if value.libraries:
                self.inputs[f"techlib_{name}"] = [path.name for path in value.libraries]
        elif isinstance(value, Path):
            self.inputs[name] = value.name
        else:
            self.inputs[name] = [item.name if isinstance(item, Path) else item for item in value]

    def write(self, paths: Iterable[Path]) -> None:
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {"stage": self.stage, "tool_inputs": self.inputs, "output": path.name}
            path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


def macro_summary(inputs: PhysicalInputs, *views: PhysicalFiles) -> dict[str, JSON]:
    """List only the macro files consumed by this tool."""
    macros: dict[str, JSON] = {}
    for index, macro in enumerate(inputs.macros):
        macros[macro.ref.package_name] = input_summary(
            macro.ref, (view.macros[index].name for view in views)
        )
    return {"macros": macros}
