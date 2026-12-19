"""Validate and serialize shared metadata for publication and catalog records."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from .references import Ref

if TYPE_CHECKING:
    from ...api.records import JSON
    from ..stages import StageLock, StagePins


def validate_lineage(
    ref: Ref,
    primary_ref: Ref | None,
    *,
    stage: str | None,
    component: str | None,
    primary: bool,
) -> None:
    if primary_ref is not None:
        if not isinstance(primary_ref, Ref) or primary_ref.revision is None:
            raise InvalidPackage("A result requires an exact primary package reference")
        if component != primary_ref.package_name:
            raise InvalidPackage(f"{ref} belongs to {component}, got upstream {primary_ref}")
    if stage is not None or component is not None:
        _validate_stage(ref, stage, component, primary=primary)


def _validate_stage(ref: Ref, stage: str | None, component: str | None, *, primary: bool) -> None:
    if primary or not isinstance(stage, str) or not stage or not isinstance(component, str):
        raise InvalidPackage(f"Expected a stage and its owning component for {ref}")
    if Ref.from_fields(component, ref.version).package_name == ref.package_name:
        raise InvalidPackage(f"Stage {stage} cannot reuse its primary name {component}")


def result_schema(value: object, owner: object) -> str:
    """Require an explicit major.minor string, including the minor zero."""
    if value is None:
        raise InvalidPackage(
            f"Missing schema_version for {owner}. Declare it and publish a new stage release."
        )
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", value
    ):
        raise InvalidPackage(f"Invalid schema_version for {owner}: {value!r}. Expected major.minor")
    return value


def component_metadata(
    kind: str | None, component: str | None, stage: str | None, schema_version: str | None
) -> dict[str, JSON]:
    result: dict[str, JSON] = {}
    if kind is not None:
        result["component_kind"] = kind
    if stage is not None:
        result.update(stage=stage, component=component)
        result["schema_version"] = result_schema(schema_version, f"{component} ({stage})")
    return result


def validate_artifact_name(name: str, *, external: bool = False) -> None:
    path = Path(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or str(path) != name:
        if external:
            raise InvalidPackage(f"Invalid external artifact name: {name!r}")
        raise InvalidPackage(
            f"Artifact would escape the package directory or alias a file: {name!r}"
        )


def validate_external_files(files: Mapping[str, Path], embedded: Iterable[str]) -> None:
    if files.keys() & embedded:
        raise InvalidPackage("An artifact name cannot be both packaged and external")
    for name, path in files.items():
        validate_artifact_name(name, external=True)
        if not isinstance(path, Path) or not path.is_absolute():
            raise InvalidPackage(f"External artifact {name!r} requires an absolute path")


def stage_metadata(
    lineage: StagePins | None,
    selections: Mapping[str, StagePins],
    results: Mapping[str, Mapping[str, str]],
    lock: StageLock | None,
    *,
    primary: bool = False,
) -> dict[str, JSON]:
    data: dict[str, JSON] = {"primary": True} if primary else {}
    if lineage:
        data["lineage"] = lineage.model_dump(mode="json")
    if selections:
        data["selected_stages"] = {
            name: p.model_dump(mode="json") for name, p in selections.items()
        }
    if results:
        data["component_results"] = {name: dict(versions) for name, versions in results.items()}
    if lock is not None:
        data["stage_lock"] = lock.model_dump(mode="json")
    return data
