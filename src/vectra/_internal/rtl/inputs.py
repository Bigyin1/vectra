"""Resolve source lists and macro artifacts from the Conan graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from subprocess import SubprocessError
from typing import TYPE_CHECKING

from ...api._rtl_configuration import BuildContext, RtlTarget
from ...api.errors import InvalidPackage
from ...api.recipes import RtlRecipe
from ...api.records import Record, Ref
from ...api.rtl import SourceList, SourceOrderBlock, _OmittedFileset
from ..dependency_graph import Graph
from ..log_sections import section, source_location
from .manifest import (
    HDL_SUFFIXES,
    PACKAGED_SOURCES_MANIFEST,
    SOURCES_MANIFEST,
    FileInputs,
    FileSet,
    SelectedTarget,
    SourcePaths,
    SourcesManifest,
    resolve_fileset,
    unselected_inputs,
)
from .metadata import has_rtl_inputs, is_rtl_model_package, read_rtl_metadata
from .tops import discover_testbench_tops, validate_tops

if TYPE_CHECKING:
    from ...api.config import VectraConfig
    from ...api.recipes import PackageRecipe

log = logging.getLogger(__name__)


def resolve_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    graph: Graph,
    top: str | None,
    target: str | None,
    context: BuildContext,
    *,
    exclude_macros: bool,
    config: VectraConfig,
    recipe: PackageRecipe | None = None,
) -> SourceList:
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections, macros = _select_components(
            graph, target, recipe=recipe, exclude_macros=exclude_macros
        )
        include_cwd = config.tool_cwd.resolve() if config.tool_cwd is not None else None
        if include_cwd is not None:
            log.debug("Header lookup starts at %s, then searches incdirs", include_cwd)
        blocks, incdirs = _resolve_components(
            graph, selections, context, include_cwd, auto_incdirs=config.auto_incdirs
        )
        sources = _merge_sources(
            graph.root_ref, blocks, macros, incdirs=incdirs, include_cwd=include_cwd
        )
    if exclude_macros:
        sources = replace(sources, blackboxes=_macro_blackboxes(graph, macros))
    log.info(
        "Collected RTL inputs (files=%d, include directories=%d, Verilog libraries=%d)",
        len(sources.files),
        len(sources.incdirs),
        len(sources.vlibs),
    )
    if top is not None:
        if recipe is None and _is_macro_primary(graph.record) and sources.tops != (top,):
            fixed_top = sources.tops[0]
            raise InvalidPackage(
                f"Hard macro or compiled memory {graph.root_ref} fixes RTL top {fixed_top!r}"
            )
        sources = replace(sources, tops=(top,))
    if sources.tops:
        log.info("Selected RTL tops: %s", ", ".join(sources.tops))
    return replace(sources, timescale=config.timescale)


def select_testbenches(
    sources: SourceList,
    ref: Ref,
    module: str | None,
) -> dict[str, SourceList]:
    """Select one or all local testbench tops from a resolved source list."""
    names = (module,) if module is not None else sources.tops
    if not names:
        raise InvalidPackage(f"Select a testbench top for {ref}")
    log.info("Selected testbenches: %s", ", ".join(names))
    return {name: replace(sources, tops=(name,)) for name in names}


def _select_components(
    graph: Graph,
    target: str | None,
    *,
    recipe: PackageRecipe | None,
    exclude_macros: bool,
) -> tuple[dict[Ref, _SourceSelection], tuple[Ref, ...]]:
    log.info(
        "Collecting RTL sources for %s (target %s)",
        graph.root_ref,
        target if target is not None else RtlTarget.DEFAULT,
    )
    dependencies, macros = _rtl_dependencies(graph, exclude_macros=exclude_macros)
    log.debug(
        "Selected %d RTL dependencies (exclude macros: %s)", len(dependencies), exclude_macros
    )
    materialized = _fetch_sources(graph, dependencies, include_root=recipe is None)
    root = (
        _declared_sources(graph, materialized[graph.root_ref], target)
        if recipe is None
        else _working_sources(recipe, target)
    )
    return _select_sources(graph, materialized, root), macros


def _select_sources(
    graph: Graph, materialized: Mapping[Ref, Record], root: _SourceSelection
) -> dict[Ref, _SourceSelection]:
    requests = {graph.root_ref: (root.configuration.name, graph.root_ref)}
    selections = {}
    for ref in graph.consumers_first:
        if ref not in requests:
            continue
        target, _ = requests[ref]
        selected = (
            root if ref == graph.root_ref else _declared_sources(graph, materialized[ref], target)
        )
        with section(
            log,
            "RTL component %s: root=%s requested=%s selected=%s dependency default=%s",
            ref,
            selected.root,
            selected.target or RtlTarget.DEFAULT,
            selected.configuration.name,
            selected.configuration.dependency_default,
        ):
            selections[ref] = selected
            _request_dependency_targets(
                graph, ref, selected.configuration, requests, materialized=materialized
            )
    return dict(reversed(selections.items()))


def _request_dependency_targets(
    graph: Graph,
    parent: Ref,
    selection: SelectedTarget,
    requests: dict[Ref, tuple[str, Ref]],
    *,
    materialized: Mapping[Ref, Record],
) -> None:
    children = {record.ref.package_name: record.ref for record in _rtl_children(graph, parent)}
    overrides = selection.definition.dependency_targets
    if unknown := overrides.keys() - children.keys():
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown direct RTL dependencies of {parent}: {names}")
    for name, child in children.items():
        if child not in materialized:
            continue
        requested = overrides.get(name, selection.dependency_default)
        log.debug(
            "RTL dependency %s -> %s: target=%s override=%s",
            parent,
            child,
            requested,
            name in overrides,
        )
        previous, requester = requests.setdefault(child, (requested, parent))
        if previous != requested:
            raise InvalidPackage(
                f"Conflicting RTL targets for {child}: "
                f"{requester} requests {previous!r}, {parent} requests {requested!r}"
            )


def _resolve_components(
    graph: Graph,
    selections: Mapping[Ref, _SourceSelection],
    context: BuildContext,
    include_cwd: Path | None,
    *,
    auto_incdirs: bool,
) -> tuple[dict[Ref, SourceList], tuple[Path, ...]]:
    resolved = {}
    for ref, selection in selections.items():
        with section(
            log,
            "RTL inputs for %s: target %s, file sets %s",
            ref,
            selection.configuration.name,
            ", ".join(selection.configuration.filesets),
        ):
            resolved[ref] = selection.resolve(ref, graph.options(ref), context)

    incdirs = _include_directories(resolved.values(), selections.values() if auto_incdirs else ())
    for ref, selection in selections.items():
        if selection.fixed_top is None and selection.configuration.definition.tops is None:
            continue
        sources = resolved[ref]
        sources = replace(sources, incdirs=incdirs, tool_cwd=include_cwd)
        validate_tops(sources, ref, selection.root / SOURCES_MANIFEST)
    return resolved, incdirs


def _include_directories(
    blocks: Iterable[SourceList], discover: Iterable[_SourceSelection]
) -> tuple[Path, ...]:
    """Give every explicit include path priority over the discovered paths."""
    directories = dict.fromkeys(path for block in blocks for path in block.incdirs)
    for selection in discover:
        local = selection.paths.header_directories()
        log.debug("Discovered %d header directories under %s", len(local), selection.root)
        directories.update(dict.fromkeys(local))
    return tuple(directories)


def _merge_sources(
    root: Ref,
    resolved: Mapping[Ref, SourceList],
    macros: tuple[Ref, ...],
    *,
    incdirs: tuple[Path, ...],
    include_cwd: Path | None,
) -> SourceList:
    blocks = resolved.values()
    files = dict.fromkeys(path for block in blocks for path in block.files)
    libraries = dict.fromkeys(path for block in blocks for path in block.vlibs)
    excluded = dict.fromkeys(
        path
        for block in blocks
        for path in block.excluded_files
        if path not in files and path not in libraries
    )
    return SourceList(
        files=tuple(files),
        target=resolved[root].target,
        context=resolved[root].context,
        incdirs=incdirs,
        tool_cwd=include_cwd,
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        macros=macros,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        excluded_files=tuple(excluded),
        _omitted_filesets=tuple(item for block in blocks for item in block._omitted_filesets),
        _order=_merge_source_order(blocks),
    )


def _merge_source_order(sources: Iterable[SourceList]) -> tuple[SourceOrderBlock, ...]:
    seen: set[Path] = set()
    order = []
    for component in sources:
        for block in component._order:
            files = tuple(path for path in block.files if path not in seen)
            if files:
                order.append(block if files == block.files else replace(block, files=files))
                seen.update(files)
    return tuple(order)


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
            log.warning("Conflicting RTL definitions for %s: %s", name, details)
    return tuple(origins)


def _fetch_sources(
    graph: Graph, dependencies: tuple[Record, ...], *, include_root: bool
) -> dict[Ref, Record]:
    refs = tuple(record.ref for record in dependencies)
    if include_root:
        refs = (*refs, graph.root_ref)
    return {record.ref: record for record in graph.get_with_sources(refs)}


def _macro_blackboxes(graph: Graph, macros: tuple[Ref, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            configuration.top
            for ref in macros
            if (configuration := read_rtl_metadata(graph.info(ref).payload)) is not None
            and configuration.top is not None
        )
    )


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
    models: tuple[Path, ...]
    if recipe.track_sources:
        root = Path(recipe.recipe_folder).resolve()
        manifest, models = SourcesManifest.load(root), ()
    else:
        root, manifest, models = _packaged_sources(recipe._package_ref, recipe._declared_files())
    return _SourceSelection(
        root,
        manifest,
        target,
        models,
        recipe if isinstance(recipe, RtlRecipe) else None,
    )


def _declared_sources(graph: Graph, record: Record, target: str | None) -> _SourceSelection:
    native_recipe = graph.loaded_recipe(record.ref)
    recipe = native_recipe if isinstance(native_recipe, RtlRecipe) else None
    from_checkout = record.has_source
    if record.is_editable:
        from_checkout = (
            recipe.track_sources if recipe is not None else not is_rtl_model_package(record)
        )
    fixed_top = _published_top(record)
    if not from_checkout:
        root, manifest, models = _packaged_sources(record.ref, record.files)
    else:
        root = graph.recipe_source_directory(record)
        manifest, models = SourcesManifest.load(root), ()
    return _SourceSelection(root, manifest, target, models, recipe, fixed_top)


def _published_top(record: Record) -> str | None:
    configuration = read_rtl_metadata(record.payload)
    if not _is_macro_primary(record):
        return None
    if configuration is None or configuration.top is None:
        raise InvalidPackage(
            f"Hard macro or compiled memory {record.ref} requires a published RTL top"
        )
    return configuration.top


@dataclass(frozen=True)
class _SourceSelection:
    root: Path
    manifest: SourcesManifest
    target: str | None
    models: tuple[Path, ...]
    recipe: RtlRecipe | None
    fixed_top: str | None = None

    @cached_property
    def configuration(self) -> SelectedTarget:
        try:
            return self.manifest.select(self.target)
        except InvalidPackage as error:
            raise InvalidPackage(
                f"{source_location(self.root / SOURCES_MANIFEST)}: {error}"
            ) from error

    def _tops(self, inputs: Mapping[str, FileInputs]) -> tuple[str, ...]:
        if self.fixed_top is not None:
            return (self.fixed_top,)
        declared = self.configuration.definition.tops
        if declared is not None:
            return tuple(dict.fromkeys(declared))
        files = tuple(
            path
            for name, item in inputs.items()
            if self.manifest.discovers_tops(name)
            for path in item.files
        )
        return discover_testbench_tops(files)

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

    @cached_property
    def paths(self) -> SourcePaths:
        return SourcePaths(self.root, self._source_variables())

    def resolve(self, ref: Ref, options: Mapping[str, str], context: BuildContext) -> SourceList:
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s", ref)
        paths = self.paths
        inputs = self._inputs(paths, ref, options, context)
        files = tuple(dict.fromkeys(file for item in inputs.values() for file in item.files))
        return SourceList(
            files=files,
            target=self.configuration.name,
            context=context,
            incdirs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.incdirs)),
            defines=tuple(self.configuration.definition.defines),
            tops=self._tops(inputs),
            vlibs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.vlibs)),
            excluded_files=tuple(path for item in inputs.values() for path in item.excluded_files),
            _order=tuple(
                SourceOrderBlock(item.files, ref, self.configuration.name, name, item.add)
                for name, item in inputs.items()
                if item.files
            ),
            _omitted_filesets=tuple(self._unselected_filesets(paths, ref, options, context)),
        )

    def _inputs(
        self,
        paths: SourcePaths,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
    ) -> dict[str, FileInputs]:
        if self.models:
            models = FileSet(add=list(map(str, self.models)))
            return {"rtl": resolve_fileset(paths, models, ())}
        result = {}
        for name in self.configuration.filesets:
            with section(log, "Resolving File Set %r in %s", name, ref):
                definition = self.manifest.filesets[name]
                selectors = definition.selected(options, context, f"{ref}, File Set {name!r}")
                item = resolve_fileset(paths, definition, selectors, name=name)
                result[name] = item
                log.debug(
                    "Files=%d exclusions=%d incdirs=%d vlibs=%d",
                    len(item.files),
                    len(item.excluded_files),
                    len(item.incdirs),
                    len(item.vlibs),
                )
        return result

    def _unselected_filesets(
        self, paths: SourcePaths, ref: Ref, options: Mapping[str, str], context: BuildContext
    ) -> Iterable[_OmittedFileset]:
        selected = frozenset(self.configuration.filesets)
        for name, definition in self.manifest.filesets.items():
            if name not in selected:
                cases = definition.selected(options, context, name, required=False)
                files = unselected_inputs(paths, definition, cases)
                if files:
                    yield _OmittedFileset(ref, name, files)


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
