"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import KW_ONLY, InitVar, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from frozendict import deepfreeze, frozendict

from .._internal.packages.references import Ref
from .errors import InvalidPackage

if TYPE_CHECKING:
    from .._internal.packages.metadata import InterfaceData, PackageMetadata

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


@dataclass(frozen=True, repr=False)
class Record:
    """A portable release with optional local files that do not affect its identity."""

    ref: Ref
    payload: JSON = None
    _: KW_ONLY
    file_names: tuple[str, ...] = ()
    has_source: bool = False
    tags: frozenset[str] = frozenset()
    interfaces: Mapping[str, InterfaceData] = field(default_factory=frozendict)
    is_editable: bool = field(default=False, compare=False)
    source: Path | None = field(default=None, compare=False)
    binary_ref: str | None = field(default=None, compare=False)
    package_id: str | None = field(default=None, compare=False)
    options: Mapping[str, str] | None = field(default=None, compare=False)
    _files: Mapping[str, Path] | None = field(default=None, compare=False)
    _external_files: Mapping[str, Path] = field(default_factory=frozendict)
    _metadata: InitVar[PackageMetadata | None] = None

    def __post_init__(self, _metadata: PackageMetadata | None) -> None:
        from .._internal.packages.metadata import PackageMetadata

        if self.source is not None and not self.has_source:
            raise ValueError("The package declares no SCM source")
        if self.options is not None:
            object.__setattr__(self, "options", frozendict(self.options))
        if self.binary_ref:
            package_id = self.binary_ref.partition(":")[2].partition("#")[0]
            if self.package_id and self.package_id != package_id:
                raise InvalidPackage(
                    f"Binary configuration differs from the selection for {self.ref}"
                )
            object.__setattr__(self, "package_id", package_id)
        if self._files is not None:
            # Materialization reuses the already validated, frozen record.
            return
        data = _metadata or PackageMetadata(
            payload=json.loads(json.dumps(self.payload, allow_nan=False)),
            files=self.file_names,
            interfaces=self.interfaces,
            tags=tuple(self.tags),
        )
        data.validate_for(self.ref)
        object.__setattr__(self, "tags", frozenset(data.tags))
        object.__setattr__(self, "payload", deepfreeze(data.payload))
        object.__setattr__(self, "file_names", tuple(sorted((*data.files, *data.external_files))))
        interfaces = {
            key: value.model_copy(update=deepfreeze(value.model_dump()))
            for key, value in data.interfaces.items()
        }
        object.__setattr__(self, "interfaces", frozendict(interfaces))
        object.__setattr__(self, "_external_files", frozendict(data.external_files))

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

    @property
    def files(self) -> Mapping[str, Path]:
        """Available paths to package artifacts, keyed by their published names."""
        return self._files if self._files is not None else frozendict()

    def _with_contents(
        self,
        *,
        files: Mapping[str, Path] | None = None,
        source: Path | None = None,
        binary_ref: str | None = None,
        package_id: str | None = None,
        options: Mapping[str, str] | None = None,
    ) -> Record:
        paths = files or {}
        if set(self.file_names) - self._external_files.keys() != paths.keys():
            raise ValueError("Installed files must match the declared file names")
        return replace(
            self,
            _files=frozendict({**paths, **self._external_files}),
            source=source,
            binary_ref=binary_ref,
            package_id=package_id or self.package_id,
            options=options if options is not None else self.options,
        )

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result: dict[str, JSON] = {
            "ref": self.ref.to_dict(),
            "payload": self.payload,
            "file_names": self.file_names,
            "has_source": self.has_source,
        }
        if self.tags:
            result["tags"] = tuple(sorted(self.tags))
        if self.interfaces:
            result["interfaces"] = {
                key: json.loads(json.dumps(dict(value))) for key, value in self.interfaces.items()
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
