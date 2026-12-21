"""Combine the selected components in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import replace
from functools import partial
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.catalog import Graph
from vectra.api.config import VectraConfig
from vectra.api.diagnostics import section
from vectra.api.errors import InvalidPackage
from vectra.api.package import Package
from vectra.api.records import Ref
from vectra_rtl.context import RtlContext

from ..metadata import read_rtl_metadata
from ..model import BuildContext, SourceLayout, SourceList, SourceOrderBlock, TopScope
from .component import ComponentSources
from .targets import macro_dependencies, select_components

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog
    from vectra.api.recipes import PackageRecipe

log = logging.getLogger("vectra." + __name__)


def _source_graph(
    catalog: Catalog | Graph,
    project: PackageRecipe | Package | Ref,
    *,
    context: BuildContext,
    config: VectraConfig | None,
    lockfile: Path | None,
) -> Graph:
    """Prepare working inputs once, including the flow's own validation."""
    if isinstance(catalog, Graph):
        return catalog
    if isinstance(project, (Ref, Package)):
        return catalog.resolve(project, lockfile=lockfile)
    if lockfile is not None:
        raise InvalidPackage("A working recipe uses its own lockfile")
    if not issubclass(project.context_type, RtlContext):
        return Graph.from_context(catalog.prepare(project).context)
    execution = catalog.prepare(project, build_context=context, config=config or VectraConfig())
    return Graph.from_context(execution.context)


def resolve_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog | Graph,
    project: PackageRecipe | Package | Ref,
    top: str | None,
    target: str | None,
    *,
    context: BuildContext,
    exclude_macros: bool,
    config: VectraConfig | None = None,
    lockfile: Path | None = None,
    readers: tuple[type[Package], ...] = (),
) -> SourceList:
    """Resolve raw inputs once, before tool preparation or a full Slang check."""
    started = perf_counter()
    graph = _source_graph(catalog, project, context=context, config=config, lockfile=lockfile)
    graph = graph.with_readers(readers)
    recipe = None if isinstance(project, (Ref, Package)) else project
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections, macros = select_components(
            graph, target, top, recipe=recipe, exclude_macros=exclude_macros
        )
        blocks = _resolve_components(graph, selections, context)
        sources = _merge_sources(
            graph.root_ref,
            blocks,
            macros,
            selections=selections,
            macro_names=_macro_blackboxes(graph, macros) if exclude_macros else (),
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
    return (
        replace(sources, macro_inputs=macro_dependencies(graph, macros))
        if exclude_macros
        else sources
    )


def _resolve_components(
    graph: Graph,
    selections: Mapping[Ref, ComponentSources],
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
            _log_skipped_models(ref, resolved[ref])

    return resolved


def _discover_incdirs(selections: Mapping[Ref, ComponentSources], *, default: bool) -> list[Path]:
    directories: list[Path] = []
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
        directories.extend(local)
    return directories


def _log_skipped_models(ref: Ref, block: SourceList) -> None:
    if block._has_blackbox_inputs:
        log.info(
            "Blackbox inputs of %s (files=%d, libraries=%d)",
            ref,
            len(block.blackbox_files),
            len(block.blackbox_vlibs),
        )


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
    selections: Mapping[Ref, ComponentSources],
    macro_names: tuple[str, ...],
) -> SourceList:
    blocks = resolved.values()
    config = selections[root].manifest
    discovered = _discover_incdirs(selections, default=config.auto_incdirs)
    blackboxes = (name for block in blocks for name in block.blackboxes)
    # Every explicit search path takes priority over discovered directories.
    explicit = (path for block in blocks for path in block.incdirs)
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
        incdirs=tuple(dict.fromkeys(chain(explicit, discovered))),
        _canonical_incdirs=True,
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        macros=macros,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        blackbox_files=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_files)),
        blackbox_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_vlibs)),
        blackboxes=tuple(dict.fromkeys(chain(blackboxes, macro_names))),
        excluded_files=tuple(excluded),
        single_unit=config.single_unit,
        _layout=_source_layout(root, resolved, selections),
    )


def _source_layout(
    root: Ref,
    resolved: Mapping[Ref, SourceList],
    selections: Mapping[Ref, ComponentSources],
) -> SourceLayout:
    blocks = resolved.values()
    config = selections[root].manifest
    omitted = tuple(item for block in blocks for item in block._layout.omitted_filesets)
    return SourceLayout(
        groups=_merge_source_order(blocks),
        soft_ip_refs=frozenset(
            ref for ref, selection in selections.items() if ref != root and selection.soft_ip
        ),
        omitted_filesets=omitted,
        omission_guards=tuple(
            partial(item.manifest.skipped_omission_roots, item.paths, item.configuration.filesets)
            for item in selections.values()
            if omitted and any(f.blackbox for f in item.manifest.filesets.values())
        ),
        auto_incdirs=config.auto_incdirs,
        sort_packages=config.sort_packages,
        auto_incdirs_overrides={
            str(ref): selection.auto_incdirs
            for ref, selection in selections.items()
            if selection.auto_incdirs is not None and selection.auto_incdirs != config.auto_incdirs
        },
        target_overrides=tuple(
            item for selection in selections.values() for item in selection.overrides
        ),
        library_owners=tuple(
            (path, ref) for ref, block in resolved.items() for path in block.vlibs
        ),
        top_scopes=tuple(
            TopScope(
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
        for block in component._layout.groups:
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


def _macro_blackboxes(graph: Graph, macros: tuple[Ref, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            configuration.top
            for ref in macros
            if (configuration := read_rtl_metadata(graph.info(ref).payload)) is not None
            and configuration.top is not None
        )
    )
