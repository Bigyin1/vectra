"""Typed access to stage results and their artifact roles."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from ..._internal.packages.metadata import result_schema
from ..errors import InvalidPackage
from ..package import Package
from ..records import Record


class StagePackage(Package):
    """A tool stage result with typed access to its published files."""

    schema_version: ClassVar[str]

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        result_schema(getattr(cls, "schema_version", None), cls.__name__)

    def __init__(self, record: Record) -> None:
        if record.stage is None:
            raise InvalidPackage(f"{record.ref} is not a stage result")
        super().__init__(record)
        self.stage = record.stage
        primary = record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{record.ref} is missing the primary reference")
        self.primary_ref = primary
        payload = record.payload
        if not isinstance(payload, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid result metadata")
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs
        self.metadata = payload

    def has_output(self, kind: str) -> bool:
        """Check the published role and file name without accessing storage."""
        name = self._outputs.get(kind)
        return isinstance(name, str) and name in self._record.file_names

    def file(self, kind: str) -> Path:
        """Return the packaged or external path for an output role."""
        name = self._outputs.get(kind)
        if isinstance(name, str):
            path = self.files.get(name)
            if path is not None:
                return path
        raise InvalidPackage(f"Package {self.ref} does not provide {kind}")
