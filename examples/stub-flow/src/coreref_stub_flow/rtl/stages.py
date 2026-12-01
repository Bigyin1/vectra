"""RTL release and source list checks."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from coreref.api.catalog import Catalog
from coreref.api.errors import InvalidPackage
from coreref.api.records import JSON, Record
from coreref.api.rtl import macro_artifacts, source_list
from coreref.tools.manifest import ManifestFile


def _check_stage(project: ManifestFile) -> None:
    if project.stage != "rtl":
        raise InvalidPackage(f"Expected stage 'rtl', got {project.stage!r}")


def publish(catalog: Catalog, project: ManifestFile) -> Record:
    _check_stage(project)
    payload = project.record.payload
    if payload is not None and not isinstance(payload, Mapping):
        raise InvalidPackage("An RTL stage needs an object payload")
    rtl = payload.get("rtl") if isinstance(payload, Mapping) else None
    if isinstance(rtl, Mapping) and rtl.get("top") is not None:
        source_list(catalog, project)
    project.record.payload = {**(payload or {}), "stage": "rtl"}
    return project.publish(catalog)


def lint(
    catalog: Catalog, project: ManifestFile, *, module: str | None, physical: bool
) -> dict[str, JSON]:
    _check_stage(project)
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
