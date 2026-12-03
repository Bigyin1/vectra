"""A stand-in for an EDA tool that reads its inputs and writes each artifact."""

import json
import sys
from hashlib import sha256
from pathlib import Path


def run(inputs: dict[str, Path], outputs: dict[str, Path]) -> None:
    """Record the input basenames and content digests for every output role."""
    used = {
        role: {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
        for role, path in inputs.items()
    }
    stage_data: dict[str, object] = {"inputs": used}
    if "sourceList" in inputs:
        sources = json.loads(inputs["sourceList"].read_text(encoding="utf-8"))
        stage_data["sources"] = [Path(path).name for path in sources["files"]]
        stage_data["defines"] = sources["defines"]
    for role, path in outputs.items():
        path.write_text(
            json.dumps({"role": role, **stage_data}, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def main(paths: Path) -> None:
    """Use the input and output paths assigned by the stage recipe."""
    plan = json.loads(paths.read_text(encoding="utf-8"))
    run(
        {role: Path(path) for role, path in plan["inputs"].items()},
        {role: Path(path) for role, path in plan["outputs"].items()},
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
