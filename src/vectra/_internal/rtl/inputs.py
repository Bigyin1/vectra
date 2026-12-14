"""Resolve source lists and macro artifacts from the Conan graph."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from subprocess import SubprocessError
from time import perf_counter
from typing import TYPE_CHECKING

from ...api._rtl_configuration import BuildContext, RtlTarget
from ...api.config import CONFIG_FILENAME, _dependency_auto_incdirs
from ...api.errors import InvalidPackage
from ...api.recipes import RtlRecipe
from ...api.records import Record, Ref
from ...api.rtl import (
    SourceList,
    SourceOrderBlock,
    _ModelGroup,
    _OmittedFileset,
    _TargetOverride,
    _TopScope,
)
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
    started = perf_counter()
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections, macros = _select_components(
            graph, target, top, recipe=recipe, exclude_macros=exclude_macros
        )
        include_cwd = config.tool_cwd.resolve() if config.tool_cwd is not None else None
        if include_cwd is not None:
            log.debug("Header lookup starts at %s, then searches incdirs", include_cwd)
        blocks = _resolve_components(graph, selections, context)
        discovered = _discover_incdirs(selections, default=config.auto_incdirs)
        sources = _merge_sources(
            graph.root_ref, blocks, macros, discovered=discovered, include_cwd=include_cwd
        )
    if exclude_macros:
        names = _macro_blackboxes(graph, macros)
        sources = replace(
            sources,
            blackboxes=tuple(dict.fromkeys((*sources.blackboxes, *names))),
            _model_groups=(*sources._model_groups, _ModelGroup(names)),
        )
    log.info(
        "Collected RTL inputs (files=%d, include directories=%d, Verilog libraries=%d) in %.1f ms",
        len(sources.files),
        len(sources.incdirs),
        len(sources.vlibs),
        (perf_counter() - started) * 1000,
    )
    if sources.tops:
        log.info("Selected RTL tops: %s", ", ".join(sources.tops))
    return replace(
        sources,
        _auto_incdirs_overrides={
            str(ref): selection.auto_incdirs
            for ref, selection in selections.items()
            if selection.auto_incdirs is not None and selection.auto_incdirs != config.auto_incdirs
        },
        _skipped_omission_roots=_skipped_omission_roots(sources, selections),
        timescale=config.timescale,
        single_unit=config.single_unit,
        pyslang_warnings=config.diagnostics.pyslang_warnings,
        _target_overrides=tuple(
            item for selection in selections.values() for item in selection.overrides
        ),
    )


def _select_components(
    graph: Graph,
    target: str | None,
    top: str | None,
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
    if top is not None:
        if root.fixed_top is not None and root.fixed_top != top:
            raise InvalidPackage(
                f"Hard macro or compiled memory {graph.root_ref} fixes RTL top {root.fixed_top!r}"
            )
        root = replace(root, fixed_top=top)
    root_targets = root.configuration.definition.dependency_targets
    if root_targets:
        _validate_root_targets(graph, root_targets, dependencies, exclude_macros=exclude_macros)
    return _select_sources(graph, materialized, root), macros


def _validate_root_targets(
    graph: Graph,
    root_targets: Mapping[str, str],
    dependencies: tuple[Record, ...],
    *,
    exclude_macros: bool,
) -> None:
    unknown = root_targets.keys() - {record.ref.package_name for record in dependencies}
    if unknown and exclude_macros:
        # A physical run may omit whole macro subtrees from the same manifest.
        all_rtl, _ = _rtl_dependencies(graph, exclude_macros=False)
        unknown.difference_update(record.ref.package_name for record in all_rtl)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown RTL dependencies of {graph.root_ref}: {names}")


def _select_sources(
    graph: Graph, materialized: Mapping[Ref, Record], root: _SourceSelection
) -> dict[Ref, _SourceSelection]:
    root_targets = root.configuration.definition.dependency_targets
    requests: defaultdict[Ref, dict[Ref, str]] = defaultdict(dict)
    selections = {}
    for ref in graph.consumers_first:
        if ref == graph.root_ref:
            selected = root
        elif ref in requests:
            selected = _requested_sources(
                graph, materialized[ref], requests[ref], root_targets.get(ref.package_name)
            )
        else:
            continue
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


def _requested_sources(
    graph: Graph, record: Record, requests: Mapping[Ref, str], root_target: str | None
) -> _SourceSelection:
    """All consumers have submitted their requests before this component is visited."""
    target = root_target or next(iter(requests.values()))
    conflicts = [(ref, value) for ref, value in requests.items() if value != target]
    if conflicts and root_target is None:
        details = ", ".join(f"{ref} requests {value!r}" for ref, value in requests.items())
        raise InvalidPackage(f"Conflicting RTL targets for {record.ref}: {details}")

    selected = _declared_sources(graph, record, target)
    if not conflicts:
        return selected
    local_target = selected.configuration.name
    overrides = tuple(
        _TargetOverride(str(record.ref), str(ref), value, target, local_target)
        for ref, value in conflicts
    )
    for item in overrides:
        log.warning(
            "Root %s selects RTL target %r for %s (selected %r). %s requested %r.",
            graph.root_ref,
            target,
            record.ref,
            local_target,
            item.requested_by,
            item.requested,
        )
    return replace(selected, overrides=overrides)


def _request_dependency_targets(
    graph: Graph,
    parent: Ref,
    selection: SelectedTarget,
    requests: defaultdict[Ref, dict[Ref, str]],
    *,
    materialized: Mapping[Ref, Record],
) -> None:
    children = {record.ref.package_name: record.ref for record in _rtl_children(graph, parent)}
    targets = selection.definition.dependency_targets
    if parent != graph.root_ref and (unknown := targets.keys() - children.keys()):
        names = ", ".join(sorted(unknown))
        raise InvalidPackage(f"Unknown direct RTL dependencies of {parent}: {names}")
    for name, child in children.items():
        if child not in materialized:
            continue
        requested = targets.get(name, selection.dependency_default)
        log.debug(
            "RTL dependency %s -> %s: target=%s override=%s",
            parent,
            child,
            requested,
            name in targets,
        )
        requests[child][parent] = requested


def _resolve_components(
    graph: Graph,
    selections: Mapping[Ref, _SourceSelection],
    context: BuildContext,
) -> dict[Ref, SourceList]:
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

    return resolved


def _discover_incdirs(
    selections: Mapping[Ref, _SourceSelection], *, default: bool
) -> dict[Ref, dict[Path, frozenset[str]]]:
    directories = {}
    for ref, selection in selections.items():
        enabled = default if selection.auto_incdirs is None else selection.auto_incdirs
        if not enabled:
            log.debug("Skipping header discovery for %s (auto_incdirs=false)", ref)
            continue
        start = perf_counter()
        local = selection.paths.header_directories()
        log.debug(
            "Discovered %d header directories under %s in %.1f ms",
            len(local),
            selection.root,
            (perf_counter() - start) * 1000,
        )
        directories[ref] = local
    return directories


def _skipped_omission_roots(
    sources: SourceList, selections: Mapping[Ref, _SourceSelection]
) -> frozenset[Path]:
    if not sources._omitted_filesets:
        return frozenset()
    roots: set[Path] = set()
    for selection in selections.values():
        selected = selection.configuration.filesets
        roots.update(selection.manifest.skipped_omission_roots(selection.paths, selected))
    return frozenset(roots)


def _protected_inputs(
    resolved: Mapping[Ref, SourceList], discovered: Mapping[Ref, Mapping[Path, frozenset[str]]]
) -> frozenset[Path]:
    """Leaf models can use headers. Encrypted models can also instantiate local RTL."""
    protected: set[Path] = set()
    for ref, block in resolved.items():
        if block._has_blackbox_inputs:
            log.info(
                "Skipping leaf models of %s in PySlang (blackbox files=%d, libraries=%d)",
                ref,
                len(block.blackbox_files),
                len(block.blackbox_vlibs),
            )
            protected.update(block.incdirs, discovered.get(ref, ()))
        if block._has_encrypted_inputs:
            log.info(
                "Keeping all inputs of %s (skipped by PySlang: encrypted files=%d, libraries=%d)",
                ref,
                len(block.encrypted_files),
                len(block.encrypted_vlibs),
            )
            protected.update(block.files, block.vlibs, block.incdirs, discovered.get(ref, ()))
    return frozenset(protected)


def _dependency_tops(block: SourceList) -> tuple[str, ...]:
    """A dependency can supply its fixed top through its own skipped models."""
    if not block.tops or not block.blackboxes:
        return block.tops
    hidden = block._matched_blackboxes(set(block.tops))
    return tuple(name for name in block.tops if name not in hidden)


def _merge_sources(
    root: Ref,
    resolved: Mapping[Ref, SourceList],
    macros: tuple[Ref, ...],
    *,
    discovered: Mapping[Ref, Mapping[Path, frozenset[str]]],
    include_cwd: Path | None,
) -> SourceList:
    blocks = resolved.values()
    # Every explicit search path takes priority over discovered directories.
    incdirs: dict[Path, frozenset[str] | None] = dict.fromkeys(
        path for block in blocks for path in block.incdirs
    )
    for directories in discovered.values():
        incdirs.update(directories)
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
        incdirs=tuple(incdirs),
        _incdir_index=incdirs,
        _protected_inputs=_protected_inputs(resolved, discovered),
        _model_groups=tuple(group for block in blocks for group in block._model_groups),
        tool_cwd=include_cwd,
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        macros=macros,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        encrypted_files=tuple(dict.fromkeys(p for block in blocks for p in block.encrypted_files)),
        encrypted_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.encrypted_vlibs)),
        blackbox_files=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_files)),
        blackbox_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_vlibs)),
        blackboxes=tuple(dict.fromkeys(name for block in blocks for name in block.blackboxes)),
        excluded_files=tuple(excluded),
        _omitted_filesets=tuple(item for block in blocks for item in block._omitted_filesets),
        _order=_merge_source_order(blocks),
        _library_owners=tuple(
            (path, ref) for ref, block in resolved.items() for path in block.vlibs
        ),
        _top_scopes=tuple(
            _TopScope(
                ref, block.target, block.files, None if ref == root else _dependency_tops(block)
            )
            for ref, block in resolved.items()
            if ref == root or block.tops
        ),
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
        config_path = record.files.get(CONFIG_FILENAME)
    else:
        root = graph.recipe_source_directory(record)
        manifest, models = SourcesManifest.load(root), ()
        config_path = root / CONFIG_FILENAME
    return _SourceSelection(
        root,
        manifest,
        target,
        models,
        recipe,
        fixed_top,
        auto_incdirs=None
        if record.ref == graph.root_ref
        else _dependency_auto_incdirs(config_path),
    )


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
    overrides: tuple[_TargetOverride, ...] = ()
    auto_incdirs: bool | None = None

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
        files = (
            path
            for name, item in inputs.items()
            if self.manifest.discovers_tops(name)
            for path in item.files
        )
        return self.manifest.discover_testbench_tops(files)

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

    def resolve(
        self,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
    ) -> SourceList:
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s", ref)
        paths = self.paths
        inputs = self._inputs(paths, ref, options, context)
        encrypted = [item for item in inputs.values() if item.encrypted]
        leaf = [item for item in inputs.values() if item.blackbox]
        files = tuple(dict.fromkeys(file for item in inputs.values() for file in item.files))
        return SourceList(
            files=files,
            target=self.configuration.name,
            context=context,
            incdirs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.incdirs)),
            defines=tuple(self.configuration.definition.defines),
            tops=self._tops(inputs),
            vlibs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.vlibs)),
            encrypted_files=tuple(dict.fromkeys(p for item in encrypted for p in item.files)),
            encrypted_vlibs=tuple(dict.fromkeys(p for item in encrypted for p in item.vlibs)),
            blackbox_files=tuple(dict.fromkeys(p for item in leaf for p in item.files)),
            blackbox_vlibs=tuple(dict.fromkeys(p for item in leaf for p in item.vlibs)),
            blackboxes=tuple(dict.fromkeys(n for item in inputs.values() for n in item.modules)),
            _model_groups=tuple(
                _ModelGroup(item.modules, item.files, item.vlibs)
                if item.blackbox
                else _ModelGroup(item.modules)
                for item in inputs.values()
                if item.blackbox or item.encrypted
            ),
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
