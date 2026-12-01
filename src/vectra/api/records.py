"""Exact references and records with consumer-owned JSON payloads."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol, TypeAlias, runtime_checkable

from frozendict import deepfreeze, frozendict

from .errors import InvalidPackage

JSON: TypeAlias = (
    bool | int | float | str | Mapping[str, "JSON"] | list["JSON"] | tuple["JSON", ...] | None
)


@runtime_checkable
class JSONSerializable(Protocol):
    """A consumer-owned payload that can serialize itself to a JSON document."""

    def to_json(self) -> str: ...


class Ref:
    """Package coordinates independent of any client, cache or registry."""

    _team: str | None
    _type: str | None

    def __init__(self, reference: str) -> None:
        from .._internal.references import parse_package_name, to_conan_reference

        try:
            logical, _, revision = reference.partition("#")
            name, self._version = logical.split("/")
            fields = parse_package_name(name)
            self._namespace, self._component, *representation = fields
            self._team, self._type = representation or (None, None)
            self._package_name = name
            self._revision = revision or None
            if to_conan_reference(self) != reference:
                raise ValueError("Noncanonical coordinates")
        except (ValueError, InvalidPackage) as error:
            raise InvalidPackage(
                f"Expected namespace.component[.team.type]/version[#revision], got {reference!r}"
            ) from error

    @classmethod
    def from_fields(  # noqa: PLR0913, PLR0917 - One argument per coordinate.
        cls,
        namespace: str,
        component: str,
        team: str | None = None,
        type: str | None = None,
        version: str | None = None,
        *,
        revision: str | None = None,
    ) -> Ref:
        """Construct from separate coordinates using the same canonical text parser."""

        if version is None:
            raise InvalidPackage("A reference requires a version")
        if (team is None) != (type is None):
            raise InvalidPackage("Specify both team and type or omit both")
        name = f"{namespace}.{component}"
        if team is not None:
            name = f"{name}.{team}.{type}"
        reference = f"{name}/{version}"
        if revision is not None:
            reference = f"{reference}#{revision}"
        ref = cls(reference)
        if ref._identity != (namespace, component, team, type, version, revision):
            raise InvalidPackage("Reference separators must not occur within coordinate fields")
        return ref

    @property
    def namespace(self) -> str:
        return self._namespace

    @property
    def component(self) -> str:
        return self._component

    @property
    def team(self) -> str | None:
        return self._team

    @property
    def type(self) -> str | None:
        return self._type

    @property
    def version(self) -> str:
        return self._version

    @property
    def revision(self) -> str | None:
        return self._revision

    @property
    def _identity(self) -> tuple[str, str, str | None, str | None, str, str | None]:
        return (
            self.namespace,
            self.component,
            self.team,
            self.type,
            self.version,
            self.revision,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Ref):
            return NotImplemented
        return self._identity == other._identity

    def __hash__(self) -> int:
        return hash(self._identity)

    def __repr__(self) -> str:
        return f"Ref({str(self)!r})"

    @property
    def package_name(self) -> str:
        """The Conan recipe name without a version."""
        return self._package_name

    def __str__(self) -> str:
        value = f"{self.package_name}/{self.version}"
        return f"{value}#{self.revision}" if self.revision is not None else value

    def __lt__(self, other: Ref) -> bool:
        if not isinstance(other, Ref):
            return NotImplemented
        return (
            self.namespace,
            self.component,
            self.team or "",
            self.type or "",
            self.version,
            self.revision or "",
        ) < (
            other.namespace,
            other.component,
            other.team or "",
            other.type or "",
            other.version,
            other.revision or "",
        )

    def to_dict(self) -> dict[str, str]:
        """Serialize package coordinates."""
        coordinates = {
            "namespace": self.namespace,
            "component": self.component,
            "version": self.version,
        }
        if self.team is not None and self.type is not None:
            coordinates.update(team=self.team, type=self.type)
        if self.revision is not None:
            coordinates["revision"] = self.revision
        return coordinates

    def without_revision(self) -> Ref:
        """Return logical coordinates without a recipe revision."""
        return Ref(str(self).partition("#")[0])


def _validate_external_files(files: Mapping[str, Path], embedded: Iterable[str]) -> None:
    if files.keys() & embedded:
        raise InvalidPackage("An artifact name cannot be both packaged and external")
    for name, path in files.items():
        artifact = Path(name)
        if artifact.is_absolute() or not artifact.parts or ".." in artifact.parts:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        if not isinstance(path, Path) or not path.is_absolute():
            raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


@dataclass
class LocalRecord:
    """Mutable metadata and file paths prepared during one CLI command."""

    _format: ClassVar[int] = 7
    ref: Ref
    payload: JSON | JSONSerializable = None
    source: Path | None = None
    files: dict[str, Path] = field(default_factory=dict)
    external_names: frozenset[str] = frozenset()

    @property
    def _packaged_files(self) -> dict[str, Path]:
        return {name: path for name, path in self.files.items() if name not in self.external_names}

    def to_json(self) -> str:
        """Serialize package metadata and paths to external artifacts."""
        if self.external_names - self.files.keys():
            raise InvalidPackage("External artifact names refer to undeclared files")
        packaged = self._packaged_files
        external = {name: self.files[name] for name in self.external_names}
        _validate_external_files(external, packaged)
        payload = self.payload
        if isinstance(payload, JSONSerializable):
            payload = json.loads(payload.to_json())
        value: dict[str, JSON] = {
            "format": self._format,
            "ref": self.ref.without_revision().to_dict(),
            "payload": payload,
        }
        if packaged:
            value["files"] = tuple(sorted(packaged))
        if external:
            value["external_files"] = {name: str(path) for name, path in external.items()}
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Record:
    """Package metadata and, when fetched, its local files and source checkout."""

    def __init__(
        self,
        ref: Ref,
        payload: JSON | JSONSerializable = None,
        *,
        file_names: tuple[str, ...] = (),
        has_source: bool = False,
        _external_files: Mapping[str, Path] | None = None,
    ) -> None:
        if isinstance(payload, JSONSerializable):
            payload = json.loads(payload.to_json())
        self._ref = ref
        self._payload: JSON = deepfreeze(json.loads(json.dumps(payload, allow_nan=False)))
        self._packaged_names = tuple(sorted(file_names))
        self._external_files: Mapping[str, Path] = frozendict(_external_files or {})
        _validate_external_files(self._external_files, self._packaged_names)
        self._file_names = tuple(sorted((*self._packaged_names, *self._external_files)))
        self._has_source = has_source
        self._files: Mapping[str, Path] | None = None
        self._source: Path | None = None
        self._is_editable = False

    @property
    def ref(self) -> Ref:
        return self._ref

    @property
    def payload(self) -> JSON:
        return self._payload

    @property
    def file_names(self) -> tuple[str, ...]:
        return self._file_names

    @property
    def has_source(self) -> bool:
        return self._has_source

    def __repr__(self) -> str:
        return f"{type(self).__name__}(ref={self.ref!r})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Record):
            return NotImplemented
        return (self.ref, self.payload, self.file_names, self.has_source, self._external_files) == (
            other.ref,
            other.payload,
            other.file_names,
            other.has_source,
            other._external_files,
        )

    def __hash__(self) -> int:
        return hash(
            (self.ref, self.payload, self.file_names, self.has_source, self._external_files)
        )

    @property
    def source(self) -> Path | None:
        """The available checkout, including a working directory selected by Conan."""
        return self._source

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
        return record

    def to_dict(self) -> dict[str, JSON]:
        """Include local paths when contents have been fetched."""
        result: dict[str, JSON] = {
            "ref": self.ref.to_dict(),
            "payload": self.payload,
            "file_names": self.file_names,
            "has_source": self.has_source,
        }
        if self._files is not None:
            result["files"] = {name: str(path) for name, path in self._files.items()}
            result["is_editable"] = self.is_editable
        if self.source is not None:
            result["source"] = str(self.source)
        return result


__all__ = [
    "JSON",
    "JSONSerializable",
    "LocalRecord",
    "Record",
    "Ref",
]
