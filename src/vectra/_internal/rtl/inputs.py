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
from ...api.config import CONFIG_FILENAME, Ordering, VectraConfig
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
from .syntax import package_names
from .tops import discover_testbench_tops, validate_tops

if TYPE_CHECKING:
    from ...api.recipes import PackageRecipe

log = logging.getLogger(__name__)


def resolve_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    graph: Graph,
    top: str | None,
    target: str | None,
    context: BuildContext,
    *,
    exclude_macros: bool,
    recipe: PackageRecipe | None = None,
    single_unit: bool = False,
) -> SourceList:
    sources = _collect_sources(
        graph,
        target,
        context,
        exclude_macros=exclude_macros,
        recipe=recipe,
        single_unit=single_unit,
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
    return sources


def resolve_testbenches(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    graph: Graph,
    recipe: PackageRecipe,
    module: str | None,
    context: BuildContext,
    *,
    target: str,
    single_unit: bool,
) -> dict[str, SourceList]:
    sources = _collect_sources(
        graph, target, context, exclude_macros=False, recipe=recipe, single_unit=single_unit
    )
    names = (module,) if module is not None else sources.tops
    if not names:
        raise InvalidPackage(f"Select a testbench top for {graph.root_ref}")
    log.info("Selected testbenches: %s", ", ".join(names))
    return {name: replace(sources, tops=(name,)) for name in names}


def _collect_sources(  # noqa: PLR0913 - Separate graph, target and compiler inputs.
    graph: Graph,
    target: str | None,
    context: BuildContext,
    *,
    exclude_macros: bool,
    recipe: PackageRecipe | None,
    single_unit: bool,
) -> SourceList:
    log.info(
        "Collecting RTL sources for %s (target %s)",
        graph.root_ref,
        target if target is not None else RtlTarget.DEFAULT,
    )
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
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
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections = _select_sources(graph, materialized, root)
        sources = _merge_sources(graph, selections, macros, context, single_unit=single_unit)
    if single_unit and exclude_macros:
        sources = replace(sources, blackboxes=_macro_blackboxes(graph, macros))
    log.info(
        "Collected RTL inputs (files=%d, include directories=%d, Verilog libraries=%d)",
        len(sources.files),
        len(sources.incdirs),
        len(sources.vlibs),
    )
    return sources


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


def _merge_sources(
    graph: Graph,
    selections: Mapping[Ref, _SourceSelection],
    macros: tuple[Ref, ...],
    context: BuildContext,
    *,
    single_unit: bool,
) -> SourceList:
    project = selections[graph.root_ref]
    resolved = {}
    for ref, selection in selections.items():
        with section(
            log,
            "RTL inputs for %s: target %s, file sets %s",
            ref,
            selection.configuration.name,
            ", ".join(selection.configuration.filesets),
        ):
            sources = selection.resolve(ref, graph.options(ref), context, single_unit=single_unit)
            if (
                selection.fixed_top is not None
                or selection.configuration.definition.tops is not None
            ):
                validate_tops(sources, ref, selection.root / SOURCES_MANIFEST)
            resolved[ref] = sources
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
        target=project.configuration.name,
        context=context,
        incdirs=tuple(dict.fromkeys(path for block in blocks for path in block.incdirs)),
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        macros=macros,
        tops=resolved[graph.root_ref].tops,
        package_files=tuple(
            dict.fromkeys(path for block in blocks for path in block.package_files)
        ),
        vlibs=tuple(libraries),
        excluded_files=tuple(excluded),
        single_unit=single_unit,
        _omitted_filesets=tuple(item for block in blocks for item in block._omitted_filesets),
        _order=(
            _merge_source_order(
                _dependency_order(order, selections[ref].config_path)
                if ref != graph.root_ref
                else order
                for ref, block in resolved.items()
                for order in block._order
            )
            if single_unit
            else ()
        ),
    )


def _dependency_order(block: SourceOrderBlock, path: Path | None) -> SourceOrderBlock:
    block = replace(block, dependency=True)
    if path is None or not path.is_file():
        return block
    options = VectraConfig.load(path).single_unit
    if options is False:
        return replace(block, ordering=Ordering.NONE)
    overrides = options.model_dump(
        include={"ordering", "discover_headers", "respect_explicit_order"}, exclude_unset=True
    )
    log.debug("Dependency ordering from %s: %s", source_location(path), overrides)
    return replace(block, **overrides)


def _merge_source_order(blocks: Iterable[SourceOrderBlock]) -> tuple[SourceOrderBlock, ...]:
    seen: set[Path] = set()
    order = []
    for block in blocks:
        files = tuple(path for path in block.files if path not in seen)
        if files or block.header_searches:
            explicit = tuple(path for path in block.explicit if path not in seen)
            order.append(replace(block, files=files, explicit=explicit))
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
    config_path = root / CONFIG_FILENAME if from_checkout else record.files.get(CONFIG_FILENAME)
    return _SourceSelection(root, manifest, target, models, recipe, fixed_top, config_path)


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
    config_path: Path | None = None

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

    def resolve(
        self, ref: Ref, options: Mapping[str, str], context: BuildContext, *, single_unit: bool
    ) -> SourceList:
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s", ref)
        paths = SourcePaths(self.root, self._source_variables())
        inputs = self._inputs(paths, ref, options, context, single_unit=single_unit)
        files = tuple(dict.fromkeys(file for item in inputs.values() for file in item.files))
        order: tuple[SourceOrderBlock, ...] = ()
        if single_unit:
            explicit = tuple(
                dict.fromkeys(path for item in inputs.values() for path in item.explicit_files)
            )
            header_searches = tuple(
                item.header_search for item in inputs.values() if item.header_search is not None
            )
            order = (SourceOrderBlock(files, explicit, header_searches),)
        return SourceList(
            files=files,
            target=self.configuration.name,
            context=context,
            package_files=tuple(path for path in files if package_names(path)),
            incdirs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.incdirs)),
            defines=tuple(self.configuration.definition.defines),
            tops=self._tops(inputs),
            vlibs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.vlibs)),
            excluded_files=tuple(path for item in inputs.values() for path in item.excluded_files),
            _order=order,
            _omitted_filesets=(
                tuple(self._unselected_filesets(paths, ref, options, context))
                if single_unit
                else ()
            ),
        )

    def _inputs(
        self,
        paths: SourcePaths,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
        *,
        single_unit: bool,
    ) -> dict[str, FileInputs]:
        if self.models:
            models = FileSet(add=list(map(str, self.models)))
            return {"rtl": resolve_fileset(paths, models, ())}
        result = {}
        for name in self.configuration.filesets:
            with section(log, "Resolving File Set %r in %s", name, ref):
                definition = self.manifest.filesets[name]
                selectors = definition.selected(options, context, f"{ref}, File Set {name!r}")
                item = resolve_fileset(
                    paths, definition, selectors, name=name, single_unit=single_unit
                )
                result[name] = item
                log.debug(
                    "Files=%d literal=%d exclusions=%d incdirs=%d header search=%s vlibs=%d",
                    len(item.files),
                    len(item.explicit_files),
                    len(item.excluded_files),
                    len(item.incdirs),
                    item.header_search is not None,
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
                files, directories = unselected_inputs(paths, definition, cases)
                if files or directories:
                    yield _OmittedFileset(ref, name, files, directories)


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
