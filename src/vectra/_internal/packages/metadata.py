"""Validate and serialize shared metadata for publication and catalog records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, JsonValue

from ...api.errors import InvalidPackage
from .references import Ref

if TYPE_CHECKING:
    from ...api.records import JSON


class PackageMetadata(BaseModel):
    """The portable vectra section of conandata.yml, without local checkout paths."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)
    payload: JsonValue
    files: tuple[str, ...] = ()
    external_files: Mapping[str, Path] = {}
    schema_id: str | None = None
    schema_version: str | None = None

    def export(self) -> dict[str, JSON]:
        """Omit empty envelope fields. Nested schemas and the payload keep their defaults."""
        data = self.model_dump(mode="json")
        return {key: value for key, value in data.items() if key == "payload" or value}

    def validate_for(self, ref: Ref) -> None:
        """Check release identity and path invariants at both sides of the registry."""
        if self.schema_version is not None or self.schema_id is not None:
            result_schema(self.schema_version, ref)
            result_schema_id(self.schema_id, ref)
        for name in self.files:
            validate_artifact_name(name)
        if self.external_files.keys() & set(self.files):
            raise InvalidPackage("An artifact name cannot be both packaged and external")
        for name, path in self.external_files.items():
            validate_artifact_name(name, external=True)
            if not path.is_absolute():
                raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


def result_schema_id(value: object, owner: object) -> str:
    """Identify a data format independently of the Python reader or recipe."""
    if value is None:
        raise InvalidPackage(
            f"Missing schema_id for {owner}. Declare it and publish a new release."
        )
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        raise InvalidPackage(f"Invalid schema_id for {owner}: {value!r}")
    return value


def result_schema(value: object, owner: object) -> str:
    """Require an explicit major.minor string, including the minor zero."""
    if value is None:
        raise InvalidPackage(
            f"Missing schema_version for {owner}. Declare it and publish a new release."
        )
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", value
    ):
        raise InvalidPackage(f"Invalid schema_version for {owner}: {value!r}. Expected major.minor")
    return value


def validate_artifact_name(name: str, *, external: bool = False) -> None:
    path = Path(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or str(path) != name:
        if external:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        raise InvalidPackage(
            f"Artifact would escape the package directory or alias a file: {name!r}"
        )
