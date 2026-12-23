"""Write a receipt in place of each output of a simulated EDA tool."""

import json
from collections.abc import Iterable
from pathlib import Path

from vectra_physical import PhysicalFiles

from vectra.api.records import JSON
from vectra.api.runtime import Result


class _StageReport:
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


def write_outputs(
    stage: str,
    result: Result,
    **tool_inputs: Path | tuple[Path | str, ...] | PhysicalFiles,
) -> Result:
    """Record the inputs passed to a stub tool in each of its generated files."""
    report = _StageReport(stage)
    for name, value in tool_inputs.items():
        report.add(name, value)
    report.write(result.outputs.values())
    return result
