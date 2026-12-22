"""Deterministic stand-ins for EDA calls. Always consume the selected files."""

import hashlib
import json
from pathlib import Path

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Artifact, Interface


class Report(Interface):
    id = "aegis.report"
    version = "1.0"
    report = Artifact()


def emit(directory: Path, filename: str, *inputs: Path) -> Path:
    """Record the ordered inputs without embedding machine-specific cache paths."""
    records = []
    for path in inputs:
        contents = path.read_bytes()
        if not contents:
            raise InvalidPackage(f"Empty input {path}")
        records.append({"file": path.name, "sha256": hashlib.sha256(contents).hexdigest()})
    output = directory / filename
    output.write_text(json.dumps({"stub": filename, "inputs": records}, indent=2))
    return output
