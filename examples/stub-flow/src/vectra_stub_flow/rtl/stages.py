"""RTL release and source list checks."""

from __future__ import annotations

from collections.abc import Mapping

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, Record
from vectra.api.rtl import macro_artifacts, source_list
from vectra.tools.manifest import ManifestFile

from ..packages import ArtifactType, LayoutPackage, StageName


def _check_stage(project: ManifestFile) -> None:
    if project.stage != StageName.RTL.value:
        raise InvalidPackage(f"Expected stage 'rtl', got {project.stage!r}")


def publish(catalog: Catalog, project: ManifestFile) -> Record:
    _check_stage(project)
    payload = project.record.payload
    if payload is not None and not isinstance(payload, Mapping):
        raise InvalidPackage("An RTL stage needs an object payload")
    rtl = payload.get("rtl") if isinstance(payload, Mapping) else None
    if isinstance(rtl, Mapping) and rtl.get("top") is not None:
        source_list(catalog, project)
    project.record.payload = {**(payload or {}), "stage": StageName.RTL.value}
    return project.publish(catalog)


def lint(
    catalog: Catalog, project: ManifestFile, *, module: str | None, physical: bool
) -> dict[str, JSON]:
    _check_stage(project)
    sources = source_list(catalog, project, module, exclude_macros=physical)
    records = macro_artifacts(catalog, sources, ArtifactType.LAYOUT.value) if physical else ()
    layouts = tuple(LayoutPackage(record) for record in records)
    return {
        "stage": StageName.RTL.value,
        "sources": [file.name for file in sources.files],
        "macro_files": [path.name for layout in layouts for path in (layout.liberty, layout.lef)],
    }
