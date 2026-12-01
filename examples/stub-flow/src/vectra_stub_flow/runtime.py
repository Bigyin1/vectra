"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, TypeAlias

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, LocalRecord, Record, Ref
from vectra.api.rtl import RtlPackage

from .packages import StageName, ToolPackage

InputPackage: TypeAlias = RtlPackage | ToolPackage
YamlStageName: TypeAlias = Annotated[StageName, Field(strict=False)]
ExtraInputs: TypeAlias = tuple[dict[str, JSON], tuple[Ref, ...]]


@dataclass(frozen=True)
class Stage:
    result: type[ToolPackage]
    parents: tuple[type[InputPackage], ...]
    prepare: Callable[[Catalog, Ref], ExtraInputs] | None = None


class StageManifest(BaseModel):
    """Downstream stages get output coordinates from the RTL selected by their inputs."""

    model_config = ConfigDict(extra="forbid", strict=True)
    stage: YamlStageName
    upstream: dict[YamlStageName, str]
    dependencies: list[str] = Field(default_factory=list)

    @classmethod
    def read(cls, path: Path) -> StageManifest:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _stage_inputs(
    catalog: Catalog, manifest: StageManifest, stage: Stage
) -> tuple[Ref, dict[StageName, InputPackage]]:
    parents = {
        parent.stage if issubclass(parent, ToolPackage) else StageName.RTL: parent
        for parent in stage.parents
    }
    if manifest.upstream.keys() != parents.keys():
        expected = tuple(name.value for name in parents)
        raise InvalidPackage(f"Stage {manifest.stage.value!r} requires upstream stages {expected}")
    packages = {
        name: parent(catalog.get(Ref(manifest.upstream[name]))) for name, parent in parents.items()
    }
    roots = {
        package.ref if isinstance(package, RtlPackage) else package.rtl_ref
        for package in packages.values()
    }
    if len(roots) != 1:
        raise InvalidPackage("Stage inputs come from different RTL releases")
    return roots.pop(), packages


def input_summary(
    package: InputPackage, files: Mapping[str, Path] | None = None
) -> dict[str, JSON]:
    paths = package.files if files is None else files
    return {
        "ref": str(package.ref),
        "files": {
            name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()
        },
    }


def _stage_report(
    catalog: Catalog, manifest: StageManifest, stage: Stage
) -> tuple[Ref, dict[str, JSON], tuple[Ref, ...]]:
    rtl, inputs = _stage_inputs(catalog, manifest, stage)
    report: dict[str, JSON] = {
        "stage": manifest.stage.value,
        "rtl_anchor": str(rtl),
        "upstream": {name.value: input_summary(package) for name, package in inputs.items()},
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
    result = stage.result
    output = Ref.from_fields(
        rtl.namespace, rtl.component, result.team.value, result.artifact_type.value, rtl.version
    )
    dependencies = (*requirements, *map(Ref, manifest.dependencies))
    outputs = result.output_names(rtl.component)
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        files = _run_tool_stub(Path(temporary), outputs, report)
        return catalog.publish(LocalRecord(output, report, files=files), dependencies=dependencies)


def lint_stage(catalog: Catalog, manifest: StageManifest, stage: Stage) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    _, report, _ = _stage_report(catalog, manifest, stage)
    return report
