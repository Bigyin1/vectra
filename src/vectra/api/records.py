"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from frozendict import deepfreeze, frozendict

from .._internal.packages.references import Ref

if TYPE_CHECKING:
    from .._internal.packages.metadata import PackageMetadata

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


@dataclass(init=False, repr=False)
class Record:
    """A portable release with optional local files that do not affect its identity."""

    _ref: Ref
    _metadata: PackageMetadata
    _has_source: bool
    _files: Mapping[str, Path] | None = field(default=None, compare=False)
    _source: Path | None = field(default=None, compare=False)
    _binary_ref: str | None = field(default=None, compare=False)
    _is_editable: bool = field(default=False, compare=False)
    _working_primary: Ref | None = field(default=None, compare=False)

    def __init__(  # noqa: PLR0913 - Public record constructor.
        self,
        ref: Ref,
        payload: JSON = None,
        *,
        file_names: tuple[str, ...] = (),
        has_source: bool = False,
        primary_ref: Ref | None = None,
        primary: bool = False,
        stage: str | None = None,
        schema_version: str | None = None,
        component: str | None = None,
        component_results: Mapping[str, Mapping[str, str]] | None = None,
        _metadata: PackageMetadata | None = None,
        _is_editable: bool = False,
    ) -> None:
        from .._internal.packages.metadata import PackageMetadata

        data = _metadata or PackageMetadata(
            payload=json.loads(json.dumps(payload, allow_nan=False)),
            files=tuple(sorted(file_names)),
            primary=primary,
            primary_ref=str(primary_ref) if primary_ref is not None else None,
            component=component,
            stage=stage,
            schema_version=schema_version,
            component_results=component_results or {},
        )
        data.validate_for(ref)
        self._ref = ref
        self._metadata = data
        self._has_source = has_source
        self._is_editable = _is_editable
        self._payload: JSON = deepfreeze(data.payload)
        self.component_results = frozendict(
            {name: frozendict(stages) for name, stages in data.component_results.items()}
        )
        self._file_names = tuple(sorted((*data.files, *data.external_files)))

    @property
    def schema_version(self) -> str | None:
        return self._metadata.schema_version

    @property
    def stage(self) -> str | None:
        """Flow-defined result key. Primary and resource packages have no stage."""
        return self._metadata.stage

    @property
    def component(self) -> str | None:
        """Owning primary name, also available on editable results."""
        return self.ref.package_name if self.is_primary else self._metadata.component

    @property
    def ref(self) -> Ref:
        return self._ref

    @property
    def payload(self) -> JSON:
        return self._payload

    @property
    def primary_ref(self) -> Ref | None:
        """Primary package reference, with an exact revision for a published result."""
        if self._working_primary is not None:
            return self._working_primary
        if self._metadata.primary_ref is not None:
            return Ref(self._metadata.primary_ref)
        return self.ref if self.is_primary else None

    @property
    def is_primary(self) -> bool:
        """Only primary packages may publish a new revision of a component version."""
        return self._metadata.primary

    @property
    def file_names(self) -> tuple[str, ...]:
        return self._file_names

    @property
    def has_source(self) -> bool:
        return self._has_source

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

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
        if set(self._metadata.files) != paths.keys():
            raise ValueError("Installed files must match the declared file names")
        if source is not None and not self.has_source:
            raise ValueError("The package declares no SCM source")
        record = copy(self)
        record._files = frozendict({**paths, **self._metadata.external_files})
        record._source = source
        record._is_editable = is_editable
        record._binary_ref = binary_ref
        return record

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result = self._metadata.export(
            exclude={"files", "external_files", "primary", "upstream", "payload"},
        )
        result.update(
            ref=self.ref.to_dict(),
            payload=self.payload,
            file_names=self.file_names,
            has_source=self.has_source,
        )
        if self.primary_ref is not None:
            result["primary_ref"] = self.primary_ref.to_dict()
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
