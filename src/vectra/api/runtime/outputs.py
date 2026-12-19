"""Typed access to stage results and their artifact roles."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.packages.metadata import result_schema
from ..errors import InvalidPackage
from ..records import Record, Ref
from ..stages import StagePins

if TYPE_CHECKING:
    from ..recipes import ComponentRecipe


class OutputKind(str, Enum):
    """Base enum for the logical file roles defined by a flow."""


class StagePackage:
    """A tool stage result with typed access to its published files."""

    schema_version: ClassVar[str]
    required_outputs: ClassVar[frozenset[OutputKind]]
    external_outputs: ClassVar[frozenset[OutputKind]] = frozenset()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        result_schema(getattr(cls, "schema_version", None), cls.__name__)

    def __init__(self, record: Record) -> None:
        published = record.schema_version
        if record.stage is None or published is None:
            raise InvalidPackage(f"{record.ref} is not a stage result")
        self.stage = record.stage
        major = self.schema_version.partition(".")[0]
        if published.partition(".")[0] != major:
            raise InvalidPackage(
                f"Incompatible result schema for {record.ref} (stage {record.stage}): "
                f"published {published}, {type(self).__name__} supports {major}.x"
            )
        primary = record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{record.ref} is missing the primary reference")
        self.published_schema_version = published
        self._record = record
        self.primary_ref = primary
        payload = record.payload
        if not isinstance(payload, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid result metadata")
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs
        self.metadata = payload

    @classmethod
    def validate_outputs(cls, stage: str, outputs: Mapping[OutputKind, Path]) -> None:
        """Apply the same artifact contract to local and published runs."""
        missing = cls.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(role.value for role in missing))
            raise InvalidPackage(f"Stage {stage!r} is missing outputs: {names}")
        for role, path in outputs.items():
            if role in cls.external_outputs:
                if not path.is_absolute():
                    raise InvalidPackage(
                        f"External output {role.value!r} requires an absolute path"
                    )
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role.value!r} is not a regular file: {path}")

    @classmethod
    def _matches(cls, recipe: ComponentRecipe) -> bool:
        return any(issubclass(stage.result, cls) for stage in recipe.stages)

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self._record.selected_stages

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def has_output(self, kind: OutputKind) -> bool:
        """Check the published role and file name without accessing storage."""
        name = self._outputs.get(kind.value)
        return isinstance(name, str) and name in self._record.file_names

    def file(self, kind: OutputKind) -> Path:
        """Return the packaged or external path for an output role."""
        name = self._outputs.get(kind.value)
        if isinstance(name, str):
            path = self.files.get(name)
            if path is not None:
                return path
        raise InvalidPackage(f"Package {self.ref} does not provide {kind.value}")
