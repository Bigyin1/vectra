"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import copy
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from frozendict import deepfreeze, frozendict

from .._internal.packages.metadata import (
    component_metadata,
    result_schema,
    stage_metadata,
    validate_external_files,
    validate_lineage,
)
from .._internal.packages.references import Ref

if TYPE_CHECKING:
    from .._internal.stages import StageLock, StagePins

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


class Record:
    """Package metadata and, when fetched, its local files and source checkout."""

    def __init__(  # noqa: PLR0913 - Explicit keyword-only record metadata.
        self,
        ref: Ref,
        payload: JSON = None,
        *,
        file_names: tuple[str, ...] = (),
        has_source: bool = False,
        _component_kind: str | None = None,
        primary_ref: Ref | None = None,
        primary: bool = False,
        stage: str | None = None,
        schema_version: str | None = None,
        component: str | None = None,
        component_results: Mapping[str, Mapping[str, str]] | None = None,
        _stage_lock: StageLock | None = None,
        _lineage: StagePins | None = None,
        _selected_stages: Mapping[str, StagePins] | None = None,
        _external_files: Mapping[str, Path] | None = None,
        _is_editable: bool = False,
    ) -> None:
        validate_lineage(ref, primary_ref, primary=primary, stage=stage, component=component)
        self._stage = stage
        self.schema_version = result_schema(schema_version, ref) if stage is not None else None
        self._component = component
        self._component_kind = _component_kind
        self._primary_ref = primary_ref
        self._primary = primary or (_component_kind is not None and stage is None)
        self.component_results = frozendict(
            {name: frozendict(stages) for name, stages in (component_results or {}).items()}
        )
        self._stage_lock = _stage_lock
        self._lineage = _lineage
        self._selected_stages = frozendict(_selected_stages or {})
        self._ref = ref
        self._payload: JSON = deepfreeze(json.loads(json.dumps(payload, allow_nan=False)))
        self._packaged_names = tuple(sorted(file_names))
        self._external_files: Mapping[str, Path] = frozendict(_external_files or {})
        validate_external_files(self._external_files, self._packaged_names)
        self._file_names = tuple(sorted((*self._packaged_names, *self._external_files)))
        self._has_source = has_source
        self._files: Mapping[str, Path] | None = None
        self._source: Path | None = None
        self._binary_ref: str | None = None
        self._is_editable = _is_editable

    @property
    def stage(self) -> str | None:
        """Flow-defined result key. Primary and resource packages have no stage."""
        return self._stage

    @property
    def component(self) -> str | None:
        """Owning primary name, also available on editable results."""
        return self.ref.package_name if self.is_primary else self._component

    @property
    def ref(self) -> Ref:
        return self._ref

    @property
    def payload(self) -> JSON:
        return self._payload

    @property
    def primary_ref(self) -> Ref | None:
        """Primary package reference, with an exact revision for a published result."""
        if self._primary_ref is not None:
            return self._primary_ref
        return self.ref if self._primary else None

    @property
    def is_primary(self) -> bool:
        """Only primary packages may publish a new revision of a component version."""
        return self.primary_ref == self.ref

    @property
    def file_names(self) -> tuple[str, ...]:
        return self._file_names

    @property
    def has_source(self) -> bool:
        return self._has_source

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

    def _identity(self) -> tuple[object, ...]:
        """Local checkouts and materialization do not change a release's identity."""
        return (
            self.ref,
            self.payload,
            self.file_names,
            self.has_source,
            self._external_files,
            self._component_kind,
            self.primary_ref,
            self.stage,
            self.schema_version,
            self.component,
            self._lineage,
            self._selected_stages,
            self.component_results,
            self._stage_lock,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Record):
            return NotImplemented
        return self._identity() == other._identity()

    __hash__ = None  # type: ignore[assignment]

    @property
    def source(self) -> Path | None:
        """The available checkout, including a working directory selected by Conan."""
        return self._source

    @property
    def binary_ref(self) -> str | None:
        """The full Conan reference for fetched artifacts, including the binary revision."""
        return self._binary_ref

    @property
    def files(self) -> Mapping[str, Path]:
        """Available paths to package artifacts, keyed by their published names."""
        return self._files if self._files is not None else frozendict()

    @property
    def is_editable(self) -> bool:
        """Whether Conan selected a working directory instead of a cached package."""
        return self._is_editable

    def _with_contents(
        self,
        *,
        files: Mapping[str, Path] | None = None,
        source: Path | None = None,
        is_editable: bool = False,
        binary_ref: str | None = None,
    ) -> Record:
        paths = files or {}
        if set(self._packaged_names) != paths.keys():
            raise ValueError("Installed files must match the declared file names")
        if source is not None and not self.has_source:
            raise ValueError("The package declares no SCM source")
        record = copy(self)
        record._files = frozendict({**paths, **self._external_files})
        record._source = source
        record._is_editable = is_editable
        record._binary_ref = binary_ref
        return record

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result: dict[str, JSON] = {
            "ref": self.ref.to_dict(),
            "payload": self.payload,
            "file_names": self.file_names,
            "has_source": self.has_source,
        }
        result.update(
            component_metadata(
                self._component_kind, self.component, self.stage, self.schema_version
            )
        )
        if self.primary_ref is not None:
            result["primary_ref"] = self.primary_ref.to_dict()

        result.update(
            stage_metadata(
                self._lineage,
                self._selected_stages,
                self.component_results,
                self._stage_lock,
            )
        )
        if self._files is not None:
            result["files"] = {name: str(path) for name, path in self._files.items()}
            result["is_editable"] = self.is_editable
        if self.binary_ref is not None:
            result["binary_ref"] = self.binary_ref
        if self.source is not None:
            result["source"] = str(self.source)
        return result


__all__ = [
    "JSON",
    "Record",
    "Ref",
]
