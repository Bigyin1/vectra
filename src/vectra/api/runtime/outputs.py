"""Typed access to stage results and their artifact roles."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..errors import InvalidPackage
from ..records import Record, Ref
from ..stages import StagePins
from ..stages.component import stage_key

if TYPE_CHECKING:
    from ..recipes import ComponentRecipe


class OutputKind(str, Enum):
    """Base enum for the logical file roles defined by a flow."""


class StagePackage:
    """A tool stage result with typed access to its published files."""

    stage: ClassVar[str]
    required_outputs: ClassVar[frozenset[OutputKind]]
    external_outputs: ClassVar[frozenset[OutputKind]] = frozenset()

    def __init__(self, record: Record) -> None:
        payload = record.payload
        if not isinstance(payload, Mapping) or record.stage != stage_key(self.stage):
            raise InvalidPackage(f"{record.ref} is not a result of stage {stage_key(self.stage)!r}")
        primary = record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{record.ref} is missing the primary reference")
        self._record = record
        self.primary_ref = primary
        outputs = payload.get("outputs", {})
        if not isinstance(outputs, Mapping):
            raise InvalidPackage(f"{record.ref} has invalid output metadata")
        self._outputs = outputs

    @classmethod
    def _matches(cls, recipe: ComponentRecipe) -> bool:
        return any(stage.result is cls for stage in recipe.stage_recipes())

    @property
    def selected_stages(self) -> Mapping[str, StagePins]:
        return self._record.selected_stages

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def file(self, kind: OutputKind) -> Path:
        """Return the packaged or external path for an output role."""
        name = self._outputs.get(kind.value)
        if isinstance(name, str):
            path = self.files.get(name)
            if path is not None:
                return path
        raise InvalidPackage(f"Package {self.ref} does not provide {kind.value}")
