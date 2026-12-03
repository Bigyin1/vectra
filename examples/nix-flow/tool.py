"""A stand-in for an EDA tool that reads its inputs and writes each artifact."""

import json
from hashlib import sha256
from pathlib import Path


def run(inputs: dict[str, Path], outputs: dict[str, Path]) -> None:
    """Record the input basenames and content digests for every output role."""
    used = {
        role: {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
        for role, path in inputs.items()
    }
    for role, path in outputs.items():
        path.write_text(
            json.dumps({"role": role, "inputs": used}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
