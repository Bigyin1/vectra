"""Combine expanded File Sets in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import chain
from pathlib import Path
from time import perf_counter

from ...packages.graph import Graph
from ...packages.records import Ref
from ..model import BuildContext, SourceList, SourceOrderBlock
from ..sources.fileset import FileInputs
from .ordering import order_files
from .packages import PackageSources

log = logging.getLogger(__name__)


def _discover_incdirs(selections: Mapping[Ref, PackageSources], *, default: bool) -> list[Path]:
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


def _merge_defines(selections: Mapping[Ref, PackageSources]) -> tuple[str, ...]:
    origins: dict[str, Ref] = {}
    for ref, selection in selections.items():
        for definition in selection.configuration.definition.defines:
            origins.setdefault(definition, ref)

    variants: dict[str, list[str]] = defaultdict(list)
    for definition in origins:
        variants[definition.partition("=")[0]].append(definition)
    for name, definitions_for_name in variants.items():
        if len(definitions_for_name) > 1:
            details = ", ".join(f"{value!r} ({origins[value]})" for value in definitions_for_name)
            log.warning("Conflicting RTL definitions for %s: %s", name, details)
    return tuple(origins)


def _groups(blocks: Iterable[FileInputs]) -> tuple[SourceOrderBlock, ...]:
    """Assign each file to the first File Set that selected it."""
    seen: set[Path] = set()
    groups = []
    for block in blocks:
        files = tuple(path for path in block.files if path not in seen)
        if files:
            groups.append(SourceOrderBlock(files, block.name))
            seen.update(files)
    return tuple(groups)


def _paths(entries: Iterable[Path]) -> tuple[Path, ...]:
    return tuple(dict.fromkeys(entries))


def _expand(
    graph: Graph, selections: Mapping[Ref, PackageSources], context: BuildContext
) -> list[FileInputs]:
    blocks = []
    for ref, package in selections.items():
        blocks.extend(package.expand(ref, graph.options(ref), context))
    return blocks


def _include_dirs(
    blocks: list[FileInputs], selections: Mapping[Ref, PackageSources], *, default: bool
) -> tuple[Path, ...]:
    explicit = (p for block in blocks for p in block.incdirs)
    return _paths(chain(explicit, _discover_incdirs(selections, default=default)))


def _excluded(
    blocks: list[FileInputs], files: tuple[Path, ...], libraries: tuple[Path, ...]
) -> tuple[Path, ...]:
    included = set(files).union(libraries)
    return _paths(p for block in blocks for p in block.excluded_files if p not in included)


def assemble(
    graph: Graph,
    root: Ref,
    selections: Mapping[Ref, PackageSources],
    macros: tuple[Ref, ...],
    *,
    context: BuildContext,
) -> SourceList:
    """Expand selected inputs in graph order, then assemble one tool-ready list."""
    blocks = _expand(graph, selections, context)
    selected = selections[root]
    leaves = [block for block in blocks if block.blackbox]
    hidden = _paths(p for block in leaves for p in block.files)
    hidden_libs = _paths(p for block in leaves for p in block.vlibs)
    groups = _groups(blocks)
    files, packages = order_files(
        groups, set(hidden).union(hidden_libs), sort_packages=selected.manifest.sort_packages
    )
    libraries = _paths(p for block in blocks for p in block.vlibs)
    target = selected.configuration
    return SourceList(
        files=files,
        groups=groups,
        package_files=packages,
        target=target.name,
        tops=(selected.fixed_top,)
        if selected.fixed_top is not None
        else tuple(target.definition.tops or ()),
        context=context,
        tools=target.definition.tools,
        defines=_merge_defines(selections),
        macros=macros,
        incdirs=_include_dirs(blocks, selections, default=selected.manifest.auto_incdirs),
        vlibs=libraries,
        blackbox_files=hidden,
        blackbox_vlibs=hidden_libs,
        blackbox_incdirs=_paths(p for block in leaves for p in block.incdirs),
        blackboxes=tuple(dict.fromkeys(name for block in leaves for name in block.modules)),
        excluded_files=_excluded(blocks, files, libraries),
    )
