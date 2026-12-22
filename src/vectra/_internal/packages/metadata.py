"""Validate and serialize shared metadata for publication and catalog records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ConfigDict, JsonValue, field_validator

from ...api.errors import InvalidPackage
from .references import Ref

if TYPE_CHECKING:
    from ...api.records import JSON


class InterfaceData(BaseModel):
    """One portable interface descriptor shared by publishers and consumers."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    version: str
    artifacts: Mapping[str, str] = {}
    metadata: Mapping[str, JsonValue] = {}
    metadata_schema: Mapping[str, JsonValue] = {}

    @property
    def payload(self) -> Mapping[str, JSON]:
        """Record freezes validated JSON arrays to tuples before exposing them."""
        return cast("Mapping[str, JSON]", self.metadata)


def package_tags(values: tuple[str, ...]) -> tuple[str, ...]:
    """Canonical representation for both declarations and persisted snapshots."""
    if not isinstance(values, tuple) or any(
        not isinstance(tag, str) or not tag or tag.strip() != tag for tag in values
    ):
        raise InvalidPackage(f"Expected a tuple of non-empty package tags, got {values!r}")
    return tuple(sorted(set(values)))


class PackageMetadata(BaseModel):
    """Combined recipe declarations and the selected binary result."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    payload: JsonValue
    files: tuple[str, ...] = ()
    external_files: Mapping[str, Path] = {}
    interfaces: Mapping[str, InterfaceData] = {}
    tags: tuple[str, ...] = ()

    _normalize_tags = field_validator("tags")(package_tags)

    @classmethod
    def read(cls, data: Mapping[str, object]) -> PackageMetadata:
        """A missing Vectra envelope is allowed only on ordinary Conan packages."""
        if "vectra" not in data and "requires" not in data:
            return cls(payload=None)
        value = data.get("vectra")
        if not isinstance(value, Mapping):
            raise InvalidPackage("Vectra metadata must be a mapping")
        if {"source", "source_path", "scm"} & value.keys():
            raise InvalidPackage("Git source must be stored in Conan SCM metadata")
        return cls.model_validate(value)

    def export(self) -> dict[str, JSON]:
        """Omit empty envelope fields. Nested schemas and the payload keep their defaults."""
        data = self.model_dump(mode="json", exclude_defaults=True)
        return {key: value for key, value in data.items() if key == "payload" or value}

    def validate_for(self, ref: Ref) -> None:
        """Check release identity and path invariants at both sides of the registry."""
        self._validate_interfaces(ref)
        self._validate_files()

    def _validate_interfaces(self, ref: Ref) -> None:
        names = set(self.files) | self.external_files.keys()
        for key, interface in self.interfaces.items():
            interface_id(key, ref)
            interface_version(interface.version, ref)
            if set(interface.artifacts.values()) - names:
                raise InvalidPackage(f"Undeclared artifact in {key} for {ref}")

    def _validate_files(self) -> None:
        for name in self.files:
            validate_artifact_name(name)
        if self.external_files.keys() & set(self.files):
            raise InvalidPackage("An artifact name cannot be both packaged and external")
        for name, path in self.external_files.items():
            validate_artifact_name(name, external=True)
            if not path.is_absolute():
                raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


def interface_id(value: object, owner: object) -> str:
    """Identify a data format independently of the Python reader or recipe."""
    if value is None:
        raise InvalidPackage(
            f"Missing interface ID for {owner}. Declare it and publish a new release."
        )
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        raise InvalidPackage(f"Invalid interface ID for {owner}: {value!r}")
    return value


def interface_version(value: object, owner: object) -> str:
    """Require an explicit major.minor string, including the minor zero."""
    if value is None:
        raise InvalidPackage(
            f"Missing interface version for {owner}. Declare it and publish a new release."
        )
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", value
    ):
        raise InvalidPackage(
            f"Invalid interface version for {owner}: {value!r}. Expected major.minor"
        )
    return value


def validate_artifact_name(name: str, *, external: bool = False) -> None:
    path = Path(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or str(path) != name:
        if external:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        raise InvalidPackage(
            f"Artifact would escape the package directory or alias a file: {name!r}"
        )


class InterfaceSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    version: str
    roles: tuple[str, ...] = ()
    metadata_schema: Mapping[str, JsonValue] = {}


class InterfaceValues(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    artifacts: Mapping[str, str] = {}
    metadata: Mapping[str, JsonValue] = {}


class BinaryResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    payload: JsonValue
    files: tuple[str, ...] = ()
    external_files: Mapping[str, Path] = {}
    interfaces: Mapping[str, InterfaceValues] = {}


class RecipeSpec(BaseModel):
    """Only declarations that are invariant across package IDs."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    format: Literal[2]
    interfaces: Mapping[str, InterfaceSpec] = {}
    tags: tuple[str, ...] = ()

    @classmethod
    def read(cls, spec: object, owner: Ref) -> RecipeSpec:
        if not isinstance(spec, Mapping):
            raise InvalidPackage("Vectra metadata must be a mapping")
        if "format" not in spec:
            raise InvalidPackage(f"Obsolete package format for {owner}. Republish this package.")
        try:
            return cls.model_validate(spec)
        except ValueError as error:
            raise InvalidPackage(f"Invalid recipe declarations for {owner}: {error}") from error

    @classmethod
    def split(
        cls, data: PackageMetadata, roles: Mapping[str, tuple[str, ...]]
    ) -> tuple[RecipeSpec, BinaryResult]:
        specs = {}
        values = {}
        for key, interface in data.interfaces.items():
            specs[key] = InterfaceSpec(
                version=interface.version,
                roles=tuple(sorted(roles.get(key, tuple(interface.artifacts)))),
                metadata_schema=interface.metadata_schema,
            )
            values[key] = InterfaceValues(
                artifacts=interface.artifacts, metadata=interface.metadata
            )
        return cls(format=2, interfaces=specs, tags=data.tags), BinaryResult(
            payload=data.payload,
            files=data.files,
            external_files=data.external_files,
            interfaces=values,
        )

    def bind(self, result: BinaryResult | None) -> PackageMetadata:
        if result and self.interfaces.keys() != result.interfaces.keys():
            raise InvalidPackage("Result interfaces differ from the recipe")
        interfaces = {}
        for key, spec in self.interfaces.items():
            values = result.interfaces[key] if result else InterfaceValues()
            if values.artifacts.keys() - set(spec.roles):
                raise InvalidPackage(f"Undeclared artifact role for {key}")
            interfaces[key] = InterfaceData(
                version=spec.version,
                metadata_schema=spec.metadata_schema,
                metadata=values.metadata,
                artifacts=values.artifacts,
            )
        return PackageMetadata(
            payload=result.payload if result else None,
            tags=self.tags,
            interfaces=interfaces,
            files=result.files if result else (),
            external_files=result.external_files if result else {},
        )
