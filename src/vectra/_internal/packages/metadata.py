"""Validate and serialize shared metadata for publication and catalog records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, JsonValue, StrictBool

from ...api.errors import InvalidPackage
from ..stages import StageLock, StagePins
from .references import Ref

if TYPE_CHECKING:
    from ...api.records import JSON


class PackageMetadata(BaseModel):
    """The portable vectra section of conandata.yml, without local checkout paths."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)
    payload: JsonValue
    files: tuple[str, ...] = ()
    external_files: Mapping[str, Path] = {}
    primary: StrictBool = False
    primary_ref: str | None = None
    component: str | None = None
    stage: str | None = None
    schema_version: str | None = None
    upstream: Mapping[str, str] = {}
    lineage: StagePins | None = None
    selected_stages: Mapping[str, StagePins] = {}
    component_results: Mapping[str, Mapping[str, str]] = {}
    stage_lock: StageLock | None = None

    def export(self, *, exclude: set[str] | None = None) -> dict[str, JSON]:
        """Omit empty envelope fields. Nested schemas and the payload keep their defaults."""
        data = self.model_dump(mode="json", exclude=exclude)
        return {key: value for key, value in data.items() if key == "payload" or value}

    def validate_for(self, ref: Ref) -> None:
        """Check release identity and path invariants at both sides of the registry."""
        if self.primary_ref is not None:
            primary = Ref(self.primary_ref)
            if primary.revision is None:
                raise InvalidPackage("A result requires an exact primary package reference")
            if self.component != primary.package_name:
                raise InvalidPackage(f"{ref} belongs to {self.component}, got upstream {primary}")
        if self.stage is not None or self.component is not None:
            self._validate_stage(ref)
        elif self.schema_version is not None:
            result_schema(self.schema_version, ref)
        self._validate_external_files()

    def _validate_external_files(self) -> None:
        if self.external_files.keys() & set(self.files):
            raise InvalidPackage("An artifact name cannot be both packaged and external")
        for name, path in self.external_files.items():
            validate_artifact_name(name, external=True)
            if not path.is_absolute():
                raise InvalidPackage(f"External artifact {name!r} requires an absolute path")

    def _validate_stage(self, ref: Ref) -> None:
        if self.primary or not self.stage or not self.component:
            raise InvalidPackage(f"Expected a stage and its owning component for {ref}")
        if Ref.from_fields(self.component, ref.version).package_name == ref.package_name:
            raise InvalidPackage(
                f"Stage {self.stage} cannot reuse its primary name {self.component}"
            )
        result_schema(self.schema_version, ref)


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
