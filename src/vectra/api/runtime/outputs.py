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
        if record.stage is None and not record.is_primary:
            raise InvalidPackage(f"{record.ref} is not a stage result")
        super().__init__(record)
        self.stage = record.stage
        if record.primary_ref is None:
            raise InvalidPackage(f"{record.ref} is missing the primary reference")
        payload = record.payload
        if payload is None and (record.is_editable or record.is_primary):
            payload = {}
        if not isinstance(payload, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid result metadata")
        self.metadata = payload
        self._outputs = self._output_names(record)

    def _output_names(self, record: Record) -> Mapping[str, object]:
        if "outputs" not in self.metadata and (record.is_editable or record.is_primary):
            return {name: name for name in record.file_names}
        outputs = self.metadata.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        return outputs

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
