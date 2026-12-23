"""Combine the selected components in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.config import VectraConfig
from vectra.api.diagnostics import section
from vectra.api.package import Package
from vectra.api.records import Ref
from vectra.api.runtime import Context
from vectra_rtl.providers import RtlResolver, RtlSelection

from ..model import (
    BuildContext,
    RtlInputs,
    SourceLayout,
    SourceList,
    SourceOrderBlock,
    TargetOverride,
    TopScope,
)
from .adapter import RtlGraph, prepare_graph, project_context, validate_root_targets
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
    ctx = project_context(catalog, project, context=context, config=config, lockfile=lockfile)
    log.info("Collecting RTL sources for %s (target %s)", ctx.ref, target or "default")
    graph = prepare_graph(ctx, resolver, context)
    root = graph.select(ctx.ref, "default" if target is None else str(target))
    if root.dependency_targets:
        validate_root_targets(ctx, tuple(graph.components), resolver, root.dependency_targets)
    log.debug("RTL build context for %s: %s", graph.root_ref, dict(context))
    with section(log, "Resolve RTL components for %s", graph.root_ref):
        selections, overrides = select_components(graph, root, top)
        blocks = _resolve_components(graph, selections)
        sources = _merge_sources(
            graph,
            blocks,
            selections,
            overrides,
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
    graph: RtlGraph, selections: Mapping[Ref, RtlSelection]
) -> dict[Ref, RtlInputs]:
    resolved = {}
    for ref, selection in selections.items():
        node = graph.components[ref]
        if node is None:
            continue
        with section(log, "RTL inputs for %s: target %s", ref, selection.name):
            resolved[ref] = node.inputs(selection, graph.context)
            _log_skipped_models(ref, resolved[ref])
    return resolved


def _discover_incdirs(
    blocks: Mapping[Ref, RtlInputs], selections: Mapping[Ref, RtlSelection], *, default: bool
) -> list[Path]:
    directories: list[Path] = []
    for ref, block in blocks.items():
        enabled = selections[ref].auto_incdirs
        if block.discover_incdirs is None or not (default if enabled is None else enabled):
            continue
        start = perf_counter()
        local = tuple(block.discover_incdirs())
        log.debug(
            "Discovered %d header directories in %s in %.1f ms",
            len(local),
            ref,
            (perf_counter() - start) * 1000,
        )
        directories.extend(local)
    return directories


def _log_skipped_models(ref: Ref, block: RtlInputs) -> None:
    if block._has_blackbox_inputs:
        log.info(
            "Blackbox inputs of %s (files=%d, libraries=%d)",
            ref,
            len(block.blackbox_files),
            len(block.blackbox_vlibs),
        )


def _dependency_tops(block: RtlInputs) -> tuple[str, ...]:
    """A dependency can supply its fixed top through its own skipped models."""
    if not block.tops or not block.blackboxes:
        return block.tops
    hidden = block._matched_blackboxes(set(block.tops))
    return tuple(name for name in block.tops if name not in hidden)


def _merge_sources(
    graph: RtlGraph,
    resolved: Mapping[Ref, RtlInputs],
    selections: Mapping[Ref, RtlSelection],
    overrides: tuple[TargetOverride, ...],
) -> SourceList:
    blocks = resolved.values()
    root = graph.root_ref
    config = selections[root]
    discovered = _discover_incdirs(resolved, selections, default=bool(config.auto_incdirs))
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
        target=config.name,
        context=graph.context,
        incdirs=tuple(dict.fromkeys(chain(explicit, discovered))),
        _canonical_incdirs=True,
        defines=_merge_defines({ref: block.defines for ref, block in resolved.items()}),
        dependencies=tuple(ref for ref in resolved if ref != root),
        omitted_dependencies=graph.omitted,
        tops=resolved[root].tops,
        vlibs=tuple(libraries),
        blackbox_files=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_files)),
        blackbox_vlibs=tuple(dict.fromkeys(p for block in blocks for p in block.blackbox_vlibs)),
        blackboxes=tuple(dict.fromkeys(chain(blackboxes, graph.blackboxes))),
        excluded_files=tuple(excluded),
        single_unit=config.single_unit,
        _layout=_source_layout(root, resolved, selections, overrides),
    )


def _source_layout(
    root: Ref,
    resolved: Mapping[Ref, RtlInputs],
    selections: Mapping[Ref, RtlSelection],
    overrides: tuple[TargetOverride, ...],
) -> SourceLayout:
    config = selections[root]
    omitted = tuple(item for block in resolved.values() for item in block.omitted_filesets)
    return SourceLayout(
        groups=_merge_source_order(resolved, selections),
        omitted_filesets=omitted,
        omission_guards=tuple(
            block.omission_guard for block in resolved.values() if omitted and block.omission_guard
        ),
        auto_incdirs=bool(config.auto_incdirs),
        sort_packages=config.sort_packages,
        auto_incdirs_overrides={
            str(ref): selection.auto_incdirs
            for ref, selection in selections.items()
            if selection.auto_incdirs is not None
            and selection.auto_incdirs != bool(config.auto_incdirs)
        },
        target_overrides=overrides,
        library_owners=tuple(
            (path, ref) for ref, block in resolved.items() for path in block.vlibs
        ),
        top_scopes=tuple(
            TopScope(
                ref,
                selections[ref].name,
                block.files,
                None if ref == root else _dependency_tops(block),
            )
            for ref, block in resolved.items()
            if ref == root or block.tops
        ),
    )


def _merge_source_order(
    sources: Mapping[Ref, RtlInputs], selections: Mapping[Ref, RtlSelection]
) -> tuple[SourceOrderBlock, ...]:
    seen: set[Path] = set()
    order = []
    for ref, component in sources.items():
        groups = component.groups or (SourceOrderBlock(component.files, ref, selections[ref].name),)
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
