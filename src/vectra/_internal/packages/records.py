"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import copy
from pathlib import Path
from typing import TypeAlias

from frozendict import deepfreeze, frozendict
from typing_extensions import TypedDict

from ..errors import InvalidPackage
from .references import Ref

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


class DirectoryRole(TypedDict):
    """A directory exposed as a single path to consumers."""

    directory: str


ArtifactRoles: TypeAlias = dict[str, list[str] | DirectoryRole]


def package_types(value: object, *, rtl: bool = False) -> tuple[str, ...]:
    """Normalize recipe declarations and published type lists in declaration order."""
    if not isinstance(value, (list, tuple)):
        raise InvalidPackage("Expected types to be a list or tuple of strings")
    if any(not isinstance(item, str) or not item or item != item.strip() for item in value):
        raise InvalidPackage("Package types must be nonempty strings without surrounding spaces")
    if len(value) != len(set(value)):
        raise InvalidPackage("Duplicate package types")
    if rtl and "rtl" not in value:
        return ("rtl", *value)
    if not value:
        raise InvalidPackage("Declare at least one package type in types")
    return tuple(value)


def _validate_packaged_name(name: str) -> None:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise InvalidPackage("Artifact would escape the package directory")


def _validate_external_files(files: Mapping[str, Path], embedded: Iterable[str]) -> None:
    if files.keys() & embedded:
        raise InvalidPackage("An artifact name cannot be both packaged and external")
    for name, path in files.items():
        artifact = Path(name)
        if artifact.is_absolute() or not artifact.parts or ".." in artifact.parts:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        if not isinstance(path, Path) or not path.is_absolute():
            raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


class Record:
    """Package metadata and, when fetched, its local files and source checkout."""

    def __init__(
        self,
        ref: Ref,
        payload: JSON = None,
        *,
        file_names: tuple[str, ...] = (),
        has_source: bool = False,
        types: tuple[str, ...],
        _external_files: Mapping[str, Path] | None = None,
        _is_editable: bool = False,
    ) -> None:
        self._types = types
        self._ref = ref
        self._payload: JSON = deepfreeze(json.loads(json.dumps(payload, allow_nan=False)))
        self._packaged_names = tuple(sorted(file_names))
        self._external_files: Mapping[str, Path] = frozendict(_external_files or {})
        _validate_external_files(self._external_files, self._packaged_names)
        self._file_names = tuple(sorted((*self._packaged_names, *self._external_files)))
        self._has_source = has_source
        self._files: Mapping[str, Path] | None = None
        self._source: Path | None = None
        self._binary_ref: str | None = None
        self._is_editable = _is_editable

    @property
    def ref(self) -> Ref:
        return self._ref

    @property
    def payload(self) -> JSON:
        return self._payload

    @property
    def types(self) -> tuple[str, ...]:
        """Groups this package contributes to in inputs.yaml."""
        return self._types

    @property
    def _allows_recipe_revisions(self) -> bool:
        """Only RTL design releases allow multiple recipe revisions per version."""
        return "rtl" in self.types and not {"compiled-memory", "techlib"}.intersection(self.types)

    @property
    def file_names(self) -> tuple[str, ...]:
        return self._file_names

    @property
    def has_source(self) -> bool:
        return self._has_source

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

    def _identity(
        self,
    ) -> tuple[Ref, JSON, tuple[str, ...], bool, Mapping[str, Path], tuple[str, ...]]:
        return (
            self.ref,
            self.payload,
            self.file_names,
            self.has_source,
            self._external_files,
            self.types,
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
            "types": self.types,
            "file_names": self.file_names,
            "has_source": self.has_source,
        }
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
