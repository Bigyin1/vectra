"""Typed access to a package in a resolved component graph."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from .errors import InvalidPackage

if TYPE_CHECKING:
    from pathlib import Path

    from .records import JSON, Record, Ref


class Package:
    """A flow's versioned view of a package. Sources are opt-in for bulk queries."""

    schema_version: ClassVar[str]
    with_sources: ClassVar[bool] = False
    required_outputs: ClassVar[frozenset[str]] = frozenset()
    external_outputs: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, record: Record) -> None:
        self.check_schema(record)
        self._record = record
        self.published_schema_version = record.schema_version

    @classmethod
    def check_schema(cls, record: Record) -> None:
        """Accept any minor within the declared major, without fetching artifacts."""
        from .._internal.packages.metadata import result_schema

        published = result_schema(record.schema_version, record.ref)
        expected = result_schema(getattr(cls, "schema_version", None), cls.__name__)
        major = expected.partition(".")[0]
        if published.partition(".")[0] != major:
            raise InvalidPackage(
                f"Incompatible result schema for {record.ref} (stage {record.stage or 'primary'}): "
                f"published {published}, {cls.__name__} supports {major}.x"
            )

    @classmethod
    def _validate_outputs(cls, stage: str, outputs: Mapping[str, Path]) -> None:
        """Apply the same artifact contract to local and published runs."""
        missing = cls.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(missing))
            raise InvalidPackage(f"Stage {stage!r} is missing outputs: {names}")
        for role, path in outputs.items():
            if role in cls.external_outputs:
                if not path.is_absolute():
                    raise InvalidPackage(f"External output {role!r} requires an absolute path")
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role!r} is not a regular file: {path}")

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def payload(self) -> JSON:
        """Immutable flow-specific metadata, also available before fetching files."""
        return self._record.payload

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    @property
    def source(self) -> Path | None:
        return self._record.source

    def file(self, name: str) -> Path:
        """Read a required artifact by its published filename."""
        if name not in self.files:
            raise InvalidPackage(f"Package {self.ref} does not provide {name}")
        return self.files[name]
