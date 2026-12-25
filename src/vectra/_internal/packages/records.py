"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass, field, replace
from pathlib import Path
from typing import TypeAlias

from frozendict import deepfreeze, frozendict

from ..errors import InvalidPackage
from .artifacts import Artifacts
from .references import Ref

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


def package_types(value: object) -> tuple[str, ...]:
    """Normalize recipe declarations and published type lists in declaration order."""
    if not isinstance(value, (list, tuple)):
        raise InvalidPackage("Expected pkg_types to be a list or tuple of strings")
    if any(not isinstance(item, str) or not item or item != item.strip() for item in value):
        raise InvalidPackage("Package types must be nonempty strings without surrounding spaces")
    if len(value) != len(set(value)):
        raise InvalidPackage("Duplicate package types")
    if not value:
        raise InvalidPackage("Declare at least one package type in pkg_types")
    return tuple(value)


@dataclass(frozen=True)
class Record:
    """Immutable recipe metadata. Local paths do not change package identity."""

    ref: Ref
    payload: JSON = field(default=None, repr=False)
    _: KW_ONLY
    pkg_types: tuple[str, ...]
    artifacts: Artifacts = field(default_factory=Artifacts)
    has_source: bool = False
    is_editable: bool = field(default=False, compare=False)
    source: Path | None = field(default=None, compare=False)
    binary_ref: str | None = field(default=None, compare=False)
    _files: Mapping[str, Path] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self._files is None:
            payload = deepfreeze(json.loads(json.dumps(self.payload, allow_nan=False)))
            object.__setattr__(self, "payload", payload)

    @property
    def _allows_recipe_revisions(self) -> bool:
        """Only RTL design releases allow multiple recipe revisions per version."""
        return "rtl" in self.pkg_types and not {"compiled-memory", "techlib"}.intersection(
            self.pkg_types
        )

    @property
    def file_names(self) -> tuple[str, ...]:
        return self.artifacts.names

    @property
    def files(self) -> Mapping[str, Path]:
        return self._files if self._files is not None else frozendict()

    def with_contents(
        self,
        *,
        files: Mapping[str, Path] | None = None,
        source: Path | None = None,
        binary_ref: str | None = None,
    ) -> Record:
        """Attach installed paths without copying the immutable payload."""
        paths = files or {}
        if set(self.artifacts.packaged) != paths.keys():
            raise ValueError("Installed files must match the declared file names")
        if source is not None and not self.has_source:
            raise ValueError("The package declares no SCM source")
        return replace(
            self,
            _files=frozendict({**paths, **self.artifacts.external}),
            source=source,
            binary_ref=binary_ref,
        )

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result: dict[str, JSON] = {
            "ref": self.ref.to_dict(),
            "payload": self.payload,
            "pkg_types": self.pkg_types,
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
