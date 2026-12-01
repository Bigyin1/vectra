"""Manifest-driven stage inputs and deterministic substitutes for EDA tools."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from coreref.api.catalog import Catalog
from coreref.api.errors import InvalidPackage
from coreref.api.records import JSON, LocalRecord, Record, Ref
from coreref.api.rtl import macro_artifacts, source_list
from coreref.tools.manifest import ManifestFile


@dataclass(frozen=True)
class Stage:
    parents: tuple[str, ...]
    view: str
    artifact_type: str
    outputs: tuple[str, ...]


STAGES = {
    "dft-rtl": Stage(("rtl",), "dft", "output", ("dft.sv",)),
    "synth": Stage(("dft-rtl",), "be", "netlist", ("netlist.v",)),
    "scan-tcl": Stage(("synth",), "dft", "scan", ("scan.tcl",)),
    "route": Stage(
        ("synth", "scan-tcl"),
        "be",
        "lib-lef",
        ("{component}.gds", "{component}.lib", "{component}.lef", "routed.v"),
    ),
    "dft-sim": Stage(("route",), "dft", "vectors", ("vectors.json",)),
}


class StageManifest(BaseModel):
    """Downstream stages get output coordinates from the RTL selected by their inputs."""

    model_config = ConfigDict(extra="forbid", strict=True)
    stage: str
    upstream: dict[str, str]
    dependencies: list[str] = Field(default_factory=list)


def read_manifest(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def publish_rtl(catalog: Catalog, project: ManifestFile) -> Record:
    if project.stage != "rtl":
        raise InvalidPackage(f"Expected stage 'rtl', got {project.stage!r}")
    payload = project.record.payload
    if payload is not None and not isinstance(payload, Mapping):
        raise InvalidPackage("An RTL stage needs an object payload")
    rtl = payload.get("rtl") if isinstance(payload, Mapping) else None
    if isinstance(rtl, Mapping) and rtl.get("top") is not None:
        source_list(catalog, project)
    project.record.payload = {**(payload or {}), "stage": "rtl"}
    return project.publish(catalog)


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


def _input_summary(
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
    catalog: Catalog, stage: str, rtl: Ref, inputs: Mapping[str, Record]
) -> tuple[dict[str, JSON], tuple[Ref, ...]]:
    report: dict[str, JSON] = {
        "stage": stage,
        "rtl_anchor": str(rtl),
        "upstream": _input_summary(inputs),
    }
    macros: dict[str, Record] = {}
    if stage in ("dft-rtl", "synth", "route"):
        sources = source_list(catalog, rtl, exclude_macros=True)
        if stage == "dft-rtl":
            report["sources"] = [path.name for path in sources.files]
        else:
            macros = {
                f"{artifact.ref.namespace}.{artifact.ref.component}": artifact
                for artifact in macro_artifacts(catalog, sources, "lib-lef")
            }
            suffixes = (".lib", ".lef", ".gds") if stage == "route" else (".lib", ".lef")
            report["macros"] = _input_summary(macros, suffixes=suffixes)
    return report, tuple(record.ref for record in (*inputs.values(), *macros.values()))


def _run_tool_stub(
    directory: Path, outputs: tuple[str, ...], report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Write receipts with tool-style filenames so callers can verify every input handoff."""
    files = {name: directory / name for name in outputs}
    for name, path in files.items():
        path.write_text(json.dumps({**report, "output": name}, sort_keys=True), encoding="utf-8")
    return files


def publish_stage(catalog: Catalog, manifest: StageManifest) -> Record:
    stage = STAGES[manifest.stage]
    rtl, inputs = _stage_inputs(catalog, manifest, stage)
    output = Ref.from_fields(
        rtl.namespace, rtl.component, stage.view, stage.artifact_type, rtl.version
    )
    report, requirements = _stage_report(catalog, manifest.stage, rtl, inputs)
    dependencies = (*requirements, *map(Ref, manifest.dependencies))
    outputs = tuple(name.format(component=rtl.component) for name in stage.outputs)
    with TemporaryDirectory(prefix="coreref-stub-stage-") as temporary:
        files = _run_tool_stub(Path(temporary), outputs, report)
        return catalog.publish(LocalRecord(output, report, files=files), dependencies=dependencies)


def _lint_rtl(
    catalog: Catalog, project: ManifestFile, module: str | None, *, physical: bool
) -> dict[str, JSON]:
    sources = source_list(catalog, project, module, exclude_macros=physical)
    artifacts = macro_artifacts(catalog, sources, "lib-lef") if physical else ()
    return {
        "stage": "rtl",
        "sources": [file.name for file in sources.files],
        "macro_files": [
            name
            for artifact in artifacts
            for name in artifact.files
            if Path(name).suffix in {".lib", ".lef"}
        ],
    }


def lint(
    catalog: Catalog, path: Path, *, module: str | None = None, physical: bool
) -> dict[str, JSON]:
    """Use a stage's existing input declaration for a read-only lint command."""
    data = read_manifest(path)
    if isinstance(data, Mapping) and data.get("stage") == "rtl":
        return _lint_rtl(catalog, ManifestFile(path), module, physical=physical)
    manifest = StageManifest.model_validate(data)
    if physical or module is not None:
        raise InvalidPackage("Physical lint and module selection expect an RTL manifest")
    if manifest.stage not in STAGES:
        raise InvalidPackage(f"Unknown stage {manifest.stage!r}")
    rtl, packages = _stage_inputs(catalog, manifest, STAGES[manifest.stage])
    report, _ = _stage_report(catalog, manifest.stage, rtl, packages)
    return report
