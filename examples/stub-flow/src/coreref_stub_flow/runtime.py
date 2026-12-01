"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeAlias

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from coreref.api.catalog import Catalog
from coreref.api.errors import InvalidPackage
from coreref.api.records import JSON, LocalRecord, Record, Ref

ExtraInputs: TypeAlias = tuple[dict[str, JSON], tuple[Ref, ...]]


@dataclass(frozen=True)
class Stage:
    parents: tuple[str, ...]
    view: str
    artifact_type: str
    outputs: tuple[str, ...]

    prepare: Callable[[Catalog, Ref], ExtraInputs] | None = None


class StageManifest(BaseModel):
    """Downstream stages get output coordinates from the RTL selected by their inputs."""

    model_config = ConfigDict(extra="forbid", strict=True)
    stage: str
    upstream: dict[str, str]
    dependencies: list[str] = Field(default_factory=list)


def read_manifest(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _rtl_anchor(name: str, package: Record) -> Ref:
    payload = package.payload
    if not isinstance(payload, Mapping) or payload.get("stage") != name:
        raise InvalidPackage(f"{package.ref} is not a result of stage {name!r}")
    if name == "rtl":
        return package.ref
    value = payload.get("rtl_anchor")
    if not isinstance(value, str):
        raise InvalidPackage(f"{package.ref} is missing the RTL reference")
    return Ref(value)


def _stage_inputs(
    catalog: Catalog, manifest: StageManifest, stage: Stage
) -> tuple[Ref, dict[str, Record]]:
    if manifest.upstream.keys() != set(stage.parents):
        raise InvalidPackage(f"Stage {manifest.stage!r} requires upstream stages {stage.parents}")
    packages = {name: catalog.get(Ref(manifest.upstream[name])) for name in stage.parents}
    roots = {_rtl_anchor(name, package) for name, package in packages.items()}
    if len(roots) != 1:
        raise InvalidPackage("Stage inputs come from different RTL releases")
    return roots.pop(), packages


def input_summary(
    packages: Mapping[str, Record], *, suffixes: tuple[str, ...] = ()
) -> dict[str, JSON]:
    return {
        name: {
            "ref": str(package.ref),
            "files": {
                key: hashlib.sha256(path.read_bytes()).hexdigest()
                for key, path in package.files.items()
                if not suffixes or Path(key).suffix in suffixes
            },
        }
        for name, package in packages.items()
    }


def _stage_report(
    catalog: Catalog, manifest: StageManifest, stage: Stage
) -> tuple[Ref, dict[str, JSON], tuple[Ref, ...]]:
    rtl, inputs = _stage_inputs(catalog, manifest, stage)
    report: dict[str, JSON] = {
        "stage": manifest.stage,
        "rtl_anchor": str(rtl),
        "upstream": input_summary(inputs),
    }
    requirements = tuple(record.ref for record in inputs.values())
    if stage.prepare is not None:
        extra, refs = stage.prepare(catalog, rtl)
        report.update(extra)
        requirements += refs
    return rtl, report, requirements


def _run_tool_stub(
    directory: Path, outputs: tuple[str, ...], report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Write receipts with tool-style filenames so callers can verify every input handoff."""
    files = {name: directory / name for name in outputs}
    for name, path in files.items():
        path.write_text(json.dumps({**report, "output": name}, sort_keys=True), encoding="utf-8")
    return files


def publish_stage(catalog: Catalog, manifest: StageManifest, stage: Stage) -> Record:
    rtl, report, requirements = _stage_report(catalog, manifest, stage)
    output = Ref.from_fields(
        rtl.namespace, rtl.component, stage.view, stage.artifact_type, rtl.version
    )
    dependencies = (*requirements, *map(Ref, manifest.dependencies))
    outputs = tuple(name.format(component=rtl.component) for name in stage.outputs)
    with TemporaryDirectory(prefix="coreref-stub-stage-") as temporary:
        files = _run_tool_stub(Path(temporary), outputs, report)
        return catalog.publish(LocalRecord(output, report, files=files), dependencies=dependencies)


def lint_stage(catalog: Catalog, manifest: StageManifest, stage: Stage) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    _, report, _ = _stage_report(catalog, manifest, stage)
    return report
