"""Resolve source lists and macro artifacts from the Conan graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from ...api.records import ComponentKind, Record, Ref
from ...api.rtl import SourceList
from ..dependency_graph import Graph
from .manifest import HDL_SUFFIXES, PACKAGED_SOURCES_MANIFEST, SourcesManifest, Target
from .metadata import is_packaged_rtl, read_rtl_metadata
from .package_order import order_package_files

if TYPE_CHECKING:
    from ...api.recipes import PackageRecipe


def resolve_sources(
    graph: Graph,
    top: str | None,
    target: str | None,
    *,
    exclude_macros: bool,
    recipe: PackageRecipe | None = None,
) -> SourceList:
    sources = _collect_sources(graph, target, exclude_macros=exclude_macros, recipe=recipe)
    payload = recipe._package_payload() if recipe is not None else graph.record.payload
    configuration = read_rtl_metadata(payload)
    default = configuration.top if configuration is not None else None
    tops: tuple[str, ...]
    if recipe is None and _is_macro_primary(graph.record):
        if top is not None and top != default:
            raise InvalidPackage(f"Hard macro {graph.root_ref} fixes RTL top {default!r}")
        tops = (default,) if default is not None else ()
    else:
        tops = (top,) if top is not None else sources.tops or ((default,) if default else ())
    return replace(sources, tops=tops)


def resolve_testbenches(
    graph: Graph, recipe: PackageRecipe, module: str | None, target: str | None
) -> dict[str, SourceList]:
    sources = _collect_sources(graph, target, exclude_macros=False, recipe=recipe)
    names = (module,) if module is not None else sources.tops
    if not names:
        raise InvalidPackage(f"Select a testbench top for {graph.root_ref}")
    return {name: replace(sources, tops=(name,)) for name in names}


def _collect_sources(
    graph: Graph, target: str | None, *, exclude_macros: bool, recipe: PackageRecipe | None
) -> SourceList:
    dependencies, macros = _rtl_dependencies(graph, exclude_macros=exclude_macros)
    materialized = _fetch_sources(graph, dependencies, include_root=recipe is None)
    packages: list[Path] = []
    files: list[Path] = []
    incdirs: list[Path] = []
    defines: dict[Ref, tuple[str, ...]] = {}
    for record in dependencies:
        package_files, sources = _declared_sources(materialized[record.ref])
        packages.extend(package_files)
        files.extend(sources.files)
        incdirs.extend(sources.incdirs)
        defines[record.ref] = sources.defines
    package_files, root = (
        _declared_sources(materialized[graph.root_ref], target)
        if recipe is None
        else _working_sources(recipe, target)
    )
    defines[graph.root_ref] = root.defines
    return SourceList(
        files=tuple(dict.fromkeys((*packages, *package_files, *files, *root.files))),
        incdirs=tuple(dict.fromkeys((*incdirs, *root.incdirs))),
        defines=_merge_defines(defines),
        macros=macros,
        tops=root.tops,
    )


def _merge_defines(groups: Mapping[Ref, tuple[str, ...]]) -> tuple[str, ...]:
    origins: dict[str, Ref] = {}
    for ref, definitions in groups.items():
        for definition in definitions:
            origins.setdefault(definition, ref)

    variants: dict[str, list[str]] = defaultdict(list)
    for definition in origins:
        variants[definition.partition("=")[0]].append(definition)
    for name, definitions_for_name in variants.items():
        if len(definitions_for_name) > 1:
            details = ", ".join(f"{value!r} ({origins[value]})" for value in definitions_for_name)
            logging.getLogger(__name__).warning(
                "Conflicting RTL definitions for %s: %s", name, details
            )
    return tuple(origins)


def _fetch_sources(
    graph: Graph, dependencies: tuple[Record, ...], *, include_root: bool
) -> dict[Ref, Record]:
    git_sources = tuple(record.ref for record in dependencies if not is_packaged_rtl(record))
    models = tuple(record.ref for record in dependencies if is_packaged_rtl(record))
    if include_root:
        if is_packaged_rtl(graph.record):
            models += (graph.root_ref,)
        else:
            git_sources += (graph.root_ref,)
    return {
        record.ref: record for record in (*graph.get(models), *graph.get_with_sources(git_sources))
    }


def macro_dependencies(graph: Graph) -> tuple[Ref, ...]:
    return _rtl_dependencies(graph, exclude_macros=True)[1]


def _rtl_dependencies(
    graph: Graph, *, exclude_macros: bool
) -> tuple[tuple[Record, ...], tuple[Ref, ...]]:
    visible = {record.ref for record in _rtl_children(graph, graph.root_ref)}
    records = []
    macros = []
    for ref in graph.consumers_first:
        if ref not in visible:
            continue
        record = graph.info(ref)
        if _is_macro_primary(record):
            macros.append(ref)
            if exclude_macros:
                continue
        records.append(record)
        visible.update(child.ref for child in _rtl_children(graph, ref))
    return tuple(reversed(records)), tuple(reversed(macros))


def _rtl_children(graph: Graph, ref: Ref) -> tuple[Record, ...]:
    return tuple(
        child
        for child in graph.dependencies(ref)
        if is_packaged_rtl(child) or (child.has_source and child.ref.team in (None, "rtl"))
    )


def _working_sources(
    recipe: PackageRecipe, target: str | None
) -> tuple[tuple[Path, ...], SourceList]:
    configuration = read_rtl_metadata(recipe._package_payload())
    name = target if target is not None else configuration.target if configuration else None
    models: tuple[Path, ...]
    if recipe.track_sources:
        root = Path(recipe.recipe_folder).resolve()
        manifest, models = SourcesManifest.load(root), ()
    else:
        root, manifest, models = _packaged_sources(recipe._package_ref, recipe._declared_files())
    selected = _select_target(
        manifest,
        name,
        recipe._package_ref,
        fixed=recipe.component_kind is ComponentKind.HARD_MACRO,
    )
    return _source_inputs(root, manifest, models, selected)


def _declared_sources(
    record: Record, target: str | None = None
) -> tuple[tuple[Path, ...], SourceList]:
    configuration = read_rtl_metadata(record.payload)
    default = configuration.target if configuration is not None else None
    if target is not None and _is_macro_primary(record) and target != default:
        raise InvalidPackage(f"Hard macro {record.ref} fixes RTL target {default!r}")
    if is_packaged_rtl(record):
        root, manifest, models = _packaged_sources(record.ref, record.files)
    else:
        if record.source is None:
            raise InvalidPackage(f"RTL component has no source checkout: {record.ref}")
        root = record.source.resolve()
        manifest, models = SourcesManifest.load(root), ()
    selected = _select_target(
        manifest,
        target if target is not None else default,
        record.ref,
        fixed=record.component_kind is ComponentKind.HARD_MACRO,
    )
    return _source_inputs(root, manifest, models, selected)


def _select_target(
    manifest: SourcesManifest, target: str | None, ref: Ref, *, fixed: bool
) -> Target:
    if fixed and target == "synth":
        return manifest.targets.get("synth", Target())
    return manifest.select(target, ref)


def _source_inputs(
    root: Path,
    manifest: SourcesManifest,
    models: tuple[Path, ...],
    selected: Target,
) -> tuple[tuple[Path, ...], SourceList]:
    packages = order_package_files(manifest.package_files(root, selected))
    return packages, SourceList(
        files=models or manifest.compilation_files(root, selected),
        incdirs=manifest.include_dirs(root, selected),
        defines=tuple(manifest.defines + selected.defines),
        tops=tuple(dict.fromkeys(selected.tops)),
    )


def _packaged_sources(
    ref: Ref,
    files: Mapping[str, Path],
) -> tuple[Path, SourcesManifest, tuple[Path, ...]]:
    if manifest := files.get(PACKAGED_SOURCES_MANIFEST):
        root = manifest.parent.resolve()
        return root, SourcesManifest.load(root, manifest_path=manifest), ()
    models = tuple(
        path.resolve()
        for name, path in files.items()
        if name.startswith("rtl/") and path.suffix.lower() in HDL_SUFFIXES
    )
    if not models:
        raise InvalidPackage(f"RTL component {ref} has no models under rtl/")
    if missing := next((path for path in models if not path.is_file()), None):
        raise InvalidPackage(f"Missing RTL model {missing} for {ref}")
    return models[0].parent, SourcesManifest(), models


def _is_macro_primary(record: Record) -> bool:
    kind = record.component_kind
    return kind is not None and kind.is_macro and record.primary_ref == record.ref
