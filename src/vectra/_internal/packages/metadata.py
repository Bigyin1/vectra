"""Validate and serialize shared metadata for publication and catalog records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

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
    """The portable vectra section of conandata.yml, without local checkout paths."""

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
