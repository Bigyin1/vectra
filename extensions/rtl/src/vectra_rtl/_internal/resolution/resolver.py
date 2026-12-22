"""Combine the selected components in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.config import VectraConfig
from vectra.api.diagnostics import section
from vectra.api.package import Package
from vectra.api.records import Ref
from vectra.api.runtime import Context
from vectra_rtl.providers import RtlResolver

from ..model import BuildContext, SourceLayout, SourceList, SourceOrderBlock, TopScope
from .adapter import RtlGraph, prepare_graph
from .component import ComponentSources
from .targets import select_components

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog
    from vectra.api.recipes import PackageRecipe

log = logging.getLogger("vectra." + __name__)


def resolve_sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
    catalog: Catalog | Context,
    project: PackageRecipe | Package | Ref | None,
    top: str | None,
    target: str | None,
    *,
    context: BuildContext,
    resolver: RtlResolver,
    config: VectraConfig | None = None,
    lockfile: Path | None = None,
) -> SourceList:
    """Resolve raw inputs once, before tool preparation or a full Slang check."""
    started = perf_counter()
    graph = prepare_graph(
        catalog,
        project,
        context=context,
        config=config,
        lockfile=lockfile,
        target=target,
        resolver=resolver,
    )
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections = select_components(graph, top)
        blocks = _resolve_components(graph, selections, context)
        sources = _merge_sources(
            graph.root_ref,
            blocks,
            graph.omitted,
            selections=selections,
            omitted_tops=graph.blackboxes,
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
    return sources


def _resolve_components(
    graph: RtlGraph,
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
            resolved[ref] = selection.resolve(ref, graph.options[ref], context)
            _log_skipped_models(ref, resolved[ref])

    return resolved


def _discover_incdirs(selections: Mapping[Ref, ComponentSources], *, default: bool) -> list[Path]:
    directories: list[Path] = []
    for ref, selection in selections.items():
        if selection.omitted or selection.provider is not None:
            continue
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
    omitted: tuple[Ref, ...],
    *,
    selections: Mapping[Ref, ComponentSources],
    omitted_tops: tuple[str, ...],
) -> SourceList:
    blocks = resolved.values()
    omitted_refs = set(omitted)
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
        dependencies=tuple(ref for ref in resolved if ref != root and ref not in omitted_refs),
        omitted_dependencies=omitted,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        blackbox_files=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_files)),
        blackbox_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_vlibs)),
        blackboxes=tuple(dict.fromkeys(chain(blackboxes, omitted_tops))),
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
        groups=_merge_source_order(resolved),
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


def _merge_source_order(sources: Mapping[Ref, SourceList]) -> tuple[SourceOrderBlock, ...]:
    seen: set[Path] = set()
    order = []
    for ref, component in sources.items():
        groups = component._layout.groups or (
            SourceOrderBlock(component.files, ref, component.target),
        )
        for block in groups:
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
