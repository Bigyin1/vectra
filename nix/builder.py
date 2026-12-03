"""Materialize one Nix package from declared inputs and a Python stage."""

from __future__ import annotations

import json
import os
import runpy
import shutil
from pathlib import Path
from typing import TypedDict


class Output(TypedDict):
    filename: str
    output: str


class Plan(TypedDict):
    inputs: dict[str, str]
    outputs: dict[str, Output]
    metadata: dict[str, object]
    tool: str | None


def output_file(spec: Output) -> Path:
    """Create the output directory and return the artifact path."""
    root = Path(os.environ[spec["output"]])
    relative = Path(spec["filename"])
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Invalid artifact path: {relative}")
    if relative.name == "release.json":
        raise ValueError(f"Artifact path uses the reserved receipt name: {relative}")
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def main() -> None:
    # Nix appends "Path" to passAsFile environment variables.
    plan_file = Path(os.environ["PLANPath"])  # noqa: SIM112
    plan: Plan = json.loads(plan_file.read_text(encoding="utf-8"))
    inputs = {role: Path(path) for role, path in plan["inputs"].items()}
    outputs = {role: output_file(spec) for role, spec in plan["outputs"].items()}
    if plan["tool"] is None:
        for role, path in outputs.items():
            shutil.copyfile(inputs[role], path)
    else:
        script = runpy.run_path(plan["tool"])
        script["run"](inputs, outputs)

    metadata = json.dumps(plan["metadata"], sort_keys=True) + "\n"
    for path in outputs.values():
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Stage did not produce {path.name}")
        (path.parent / "release.json").write_text(metadata, encoding="utf-8")


if __name__ == "__main__":
    main()
