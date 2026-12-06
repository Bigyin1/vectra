"""Resolve source lists and macro artifacts from the Conan graph."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.query import SearchQuery
from ...api.records import LocalRecord, Record, Ref
from ...api.rtl import SourceList
from ..dependency_graph import Graph
from .manifest import HDL_SUFFIXES, PACKAGED_SOURCES_MANIFEST, SourcesManifest
from .metadata import RtlConfiguration, is_packaged_rtl

if TYPE_CHECKING:
    from ...api.catalog import Catalog


def resolve_macro_artifacts(
    catalog: Catalog, sources: SourceList, artifact_type: str
) -> tuple[Record, ...]:
    return tuple(_macro_artifact(catalog, macro, artifact_type) for macro in sources.macros)


def _macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    if catalog.info(macro).component_kind is not None:
        return catalog.get_result(macro, artifact_type)

    return _legacy_macro_artifact(catalog, macro, artifact_type)


def _legacy_macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    query = SearchQuery.for_component(macro, type=artifact_type, version=macro.version)
    compatible = []
    for candidate in catalog.search_refs(query, all_revisions=True):
        if candidate == macro:
            continue
        graph = Graph(catalog, candidate)
        if any(record.ref == macro for record in graph.records):
            compatible.append(graph)
    if not compatible:
        raise NotFound(f"No {artifact_type!r} artifact for RTL macro {macro}")
    if len(compatible) > 1:
        raise Conflict(f"Multiple {artifact_type!r} artifacts for RTL macro {macro}")
    return compatible[0].artifact()


def resolve_sources(
    graph: Graph, top: str | None, target: str | None, *, exclude_macros: bool
) -> SourceList:
    sources = _collect_sources(graph, target, exclude_macros=exclude_macros)
    return replace(sources, tops=_top_modules(graph.record, top, sources.tops))


def resolve_testbenches(
    graph: Graph, module: str | None, target: str | None
) -> dict[str, SourceList]:
    sources = _collect_sources(graph, target, exclude_macros=False)
    names = (module,) if module is not None else sources.tops
    if not names:
        raise InvalidPackage(f"Select a testbench top for {graph.record.ref}")
    return {name: replace(sources, tops=(name,)) for name in names}


def _collect_sources(graph: Graph, target: str | None, *, exclude_macros: bool) -> SourceList:
    dependencies, macros = _rtl_dependencies(graph, exclude_macros=exclude_macros)
    packages: list[Path] = []
    files: list[Path] = []
    incdirs: list[Path] = []
    defines: list[str] = []
    for record in dependencies:
        package_files, sources = _declared_sources(graph, record)
        packages.extend(package_files)
        files.extend(sources.files)
        incdirs.extend(sources.incdirs)
        defines.extend(sources.defines)
    package_files, root = _declared_sources(graph, graph.record, target)
    return SourceList(
        files=tuple(dict.fromkeys((*packages, *package_files, *files, *root.files))),
        incdirs=tuple(dict.fromkeys((*incdirs, *root.incdirs))),
        defines=tuple(dict.fromkeys((*defines, *root.defines))),
        macros=macros,
        tops=root.tops,
    )


def _rtl_dependencies(
    graph: Graph, *, exclude_macros: bool
) -> tuple[tuple[LocalRecord | Record, ...], tuple[Ref, ...]]:
    root = graph.record.ref
    visible = {root}
    records = []
    macros = []
    for ref in graph.consumers_first:
        if ref not in visible:
            continue
        record = graph.info(ref)
        configuration = RtlConfiguration.from_payload(record.payload)
        if ref != root and configuration is not None and configuration.is_macro:
            macros.append(ref)
            if exclude_macros:
                continue
        if ref != root:
            records.append(record)
        visible.update(
            child.ref
            for child in graph.dependencies(ref)
            if is_packaged_rtl(child) or (child.has_source and child.ref.team in (None, "rtl"))
        )
    return tuple(reversed(records)), tuple(reversed(macros))


def _declared_sources(
    graph: Graph, record: LocalRecord | Record, target: str | None = None
) -> tuple[tuple[Path, ...], SourceList]:
    name = _target_name(record, target)
    root, manifest, models = _component_sources(graph, record)
    selected = manifest.select(name, record.ref)
    return manifest.package_files(root, selected), SourceList(
        files=models or manifest.compilation_files(root, selected),
        incdirs=manifest.include_dirs(root, selected),
        defines=tuple(manifest.defines + selected.defines),
        tops=tuple(dict.fromkeys(selected.tops)),
    )


def _component_sources(
    graph: Graph, record: LocalRecord | Record
) -> tuple[Path, SourcesManifest, tuple[Path, ...]]:
    if is_packaged_rtl(record):
        installed = record if isinstance(record, LocalRecord) else graph.get((record.ref,))[0]
        return _packaged_sources(installed)
    checkout = (
        record if isinstance(record, LocalRecord) else graph.get_with_sources((record.ref,))[0]
    )
    if checkout.source is None:
        raise InvalidPackage(f"RTL component has no source checkout: {record.ref}")
    root = checkout.source.resolve()
    return root, SourcesManifest.load(root), ()


def _packaged_sources(
    record: LocalRecord | Record,
) -> tuple[Path, SourcesManifest, tuple[Path, ...]]:
    if manifest := record.files.get(PACKAGED_SOURCES_MANIFEST):
        root = manifest.parent.resolve()
        return root, SourcesManifest.load(root, manifest_path=manifest), ()
    models = tuple(
        path.resolve()
        for name, path in record.files.items()
        if name.startswith("rtl/") and path.suffix.lower() in HDL_SUFFIXES
    )
    if not models:
        raise InvalidPackage(f"RTL component {record.ref} has no models under rtl/")
    if missing := next((path for path in models if not path.is_file()), None):
        raise InvalidPackage(f"Missing RTL model {missing} for {record.ref}")
    return models[0].parent, SourcesManifest(), models


def _target_name(record: LocalRecord | Record, requested: str | None) -> str | None:
    configuration = RtlConfiguration.from_payload(record.payload)
    default = configuration.target if configuration is not None else None
    if requested is None:
        return default
    if (
        isinstance(record, Record)
        and configuration
        and configuration.is_macro
        and requested != default
    ):
        raise InvalidPackage(f"Hard macro {record.ref} fixes RTL target {default!r}")
    return requested


def _top_modules(
    record: LocalRecord | Record, top: str | None, suggested: tuple[str, ...]
) -> tuple[str, ...]:
    configuration = RtlConfiguration.from_payload(record.payload)
    default = configuration.top if configuration is not None else None
    if isinstance(record, Record) and configuration and configuration.is_macro:
        if top is not None and top != default:
            raise InvalidPackage(f"Hard macro {record.ref} fixes RTL top {default!r}")
        return (default,) if default is not None else ()
    if top is not None:
        return (top,)
    return suggested or ((default,) if default is not None else ())
