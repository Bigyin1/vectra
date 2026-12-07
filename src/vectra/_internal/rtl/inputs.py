"""Resolve source lists and macro artifacts from the Conan graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from subprocess import SubprocessError
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from ...api.recipes import RtlRecipe
from ...api.records import ComponentKind, Record, Ref
from ...api.rtl import SourceList
from ..dependency_graph import Graph
from .manifest import (
    HDL_SUFFIXES,
    HEADER_SUFFIXES,
    PACKAGED_SOURCES_MANIFEST,
    SourcePaths,
    SourcesManifest,
    Target,
)
from .metadata import has_rtl_inputs, is_rtl_model_package, read_rtl_metadata
from .package_order import order_package_files

if TYPE_CHECKING:
    from ...api.recipes import PackageRecipe


@dataclass(frozen=True)
class SourceContribution:
    """The inputs one component supplied before merging the compiler lists."""

    root: Path
    sources: SourceList
    record: Record | None


def resolve_sources(  # noqa: PLR0913 - The internal report optionally collects component inputs.
    graph: Graph,
    top: str | None,
    target: str | None,
    *,
    exclude_macros: bool,
    recipe: PackageRecipe | None = None,
    origins: dict[Ref, SourceContribution] | None = None,
) -> SourceList:
    sources = _collect_sources(
        graph, target, exclude_macros=exclude_macros, recipe=recipe, origins=origins
    )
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
    graph: Graph,
    target: str | None,
    *,
    exclude_macros: bool,
    recipe: PackageRecipe | None,
    origins: dict[Ref, SourceContribution] | None = None,
) -> SourceList:
    dependencies, macros = _rtl_dependencies(graph, exclude_macros=exclude_macros)
    materialized = _fetch_sources(graph, dependencies, include_root=recipe is None)
    selections = {
        record.ref: _declared_sources(graph, materialized[record.ref]) for record in dependencies
    }
    selections[graph.root_ref] = (
        _declared_sources(graph, materialized[graph.root_ref], target)
        if recipe is None
        else _working_sources(recipe, target)
    )
    return _merge_sources(selections, selections[graph.root_ref], macros, origins)


def _merge_sources(
    selections: Mapping[Ref, _SourceSelection],
    project: _SourceSelection,
    macros: tuple[Ref, ...],
    origins: dict[Ref, SourceContribution] | None,
) -> SourceList:
    leading_files: list[Path] = []
    files: list[Path] = []
    package_files: list[Path] = []
    incdirs: list[Path] = []
    vlibs: list[Path] = []
    defines: dict[Ref, tuple[str, ...]] = {}
    for ref, selection in selections.items():
        leading, sources = selection.resolve(single_unit=project.manifest.single_unit)
        if origins is not None:
            origins[ref] = SourceContribution(selection.root, sources, selection.record)
        leading_files.extend(leading)
        files.extend(sources.files)
        package_files.extend(sources.package_files)
        incdirs.extend(sources.incdirs)
        vlibs.extend(sources.vlibs)
        defines[ref] = sources.defines
    return SourceList(
        files=tuple(dict.fromkeys((*leading_files, *files))),
        incdirs=tuple(dict.fromkeys(incdirs)),
        defines=_merge_defines(defines),
        macros=macros,
        tops=tuple(dict.fromkeys(project.target.tops)),
        single_unit=project.manifest.single_unit,
        package_files=tuple(dict.fromkeys(package_files)),
        vlibs=tuple(dict.fromkeys(vlibs)),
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
    records = (*dependencies, graph.record) if include_root else dependencies
    git_sources = tuple(record.ref for record in records if record.has_source)
    models = tuple(record.ref for record in records if not record.has_source)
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
    return tuple(child for child in graph.dependencies(ref) if has_rtl_inputs(child))


def _working_sources(recipe: PackageRecipe, target: str | None) -> _SourceSelection:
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
    return _SourceSelection(
        root, manifest, selected, models, recipe if isinstance(recipe, RtlRecipe) else None
    )


def _declared_sources(graph: Graph, record: Record, target: str | None = None) -> _SourceSelection:
    native_recipe = graph.loaded_recipe(record.ref)
    recipe = native_recipe if isinstance(native_recipe, RtlRecipe) else None
    from_checkout = record.has_source
    if record.is_editable:
        from_checkout = (
            recipe.track_sources if recipe is not None else not is_rtl_model_package(record)
        )
    configuration = read_rtl_metadata(record.payload)
    default = configuration.target if configuration is not None else None
    if target is not None and _is_macro_primary(record) and target != default:
        raise InvalidPackage(f"Hard macro {record.ref} fixes RTL target {default!r}")
    if not from_checkout:
        root, manifest, models = _packaged_sources(record.ref, record.files)
    else:
        root = graph.recipe_source_directory(record)
        manifest, models = SourcesManifest.load(root), ()
    selected = _select_target(
        manifest,
        target if target is not None else default,
        record.ref,
        fixed=record.component_kind is ComponentKind.HARD_MACRO,
    )
    return _SourceSelection(root, manifest, selected, models, recipe, record)


def _select_target(
    manifest: SourcesManifest, target: str | None, ref: Ref, *, fixed: bool
) -> Target:
    if fixed and target == "synth":
        return manifest.targets.get("synth", Target())
    return manifest.select(target, ref)


@dataclass(frozen=True)
class _SourceSelection:
    root: Path
    manifest: SourcesManifest
    target: Target
    models: tuple[Path, ...]
    recipe: RtlRecipe | None
    record: Record | None = None

    def _source_variables(self) -> Mapping[str, str]:
        if self.recipe is None:
            return {}
        try:
            values = self.recipe.source_variables_hook(self.root)
        except (OSError, ValueError, SubprocessError) as error:
            raise InvalidPackage(
                f"Could not prepare source variables for {self.root}: {error}"
            ) from error
        if not isinstance(values, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in values.items()
        ):
            raise InvalidPackage(f"Source variables for {self.root} must be a mapping of strings")
        return values

    def resolve(self, *, single_unit: bool) -> tuple[tuple[Path, ...], SourceList]:
        manifest, target = self.manifest, self.target
        paths = SourcePaths(self.root, self._source_variables())
        files = self.models or manifest.compilation_files(paths, target)
        leading = (
            tuple(path for path in files if path.suffix in HEADER_SUFFIXES) if single_unit else ()
        )
        package_files = order_package_files(files)
        return (*leading, *package_files), SourceList(
            files=files,
            package_files=package_files,
            incdirs=manifest.include_dirs(paths, target, models=self.models),
            defines=tuple(manifest.defines + target.defines),
            vlibs=manifest.verilog_libraries(paths, target),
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
