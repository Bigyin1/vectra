"""Combine expanded File Sets in dependency order."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

from ...packages.graph import Graph
from ...packages.records import Ref
from ..model import BuildContext, SourceList, SourceOrderBlock
from ..sources.fileset import FileInputs
from .ordering import order_files
from .packages import PackageSources

log = logging.getLogger(__name__)


def _merge_defines(origins: Mapping[str, Ref]) -> tuple[str, ...]:
    variants: dict[str, list[str]] = defaultdict(list)
    for definition in origins:
        variants[definition.partition("=")[0]].append(definition)
    for name, definitions_for_name in variants.items():
        if len(definitions_for_name) > 1:
            details = ", ".join(f"{value!r} ({origins[value]})" for value in definitions_for_name)
            log.warning("Conflicting RTL definitions for %s: %s", name, details)
    return tuple(origins)


def _groups(blocks: Iterable[FileInputs]) -> tuple[tuple[SourceOrderBlock, ...], dict[Path, str]]:
    """Assign each file to the first File Set that selected it."""
    seen: set[Path] = set()
    groups = []
    types: dict[Path, str] = {}
    for block in blocks:
        files = tuple(path for path in block.files if path not in seen)
        if files:
            groups.append(SourceOrderBlock(files, block.name))
            types.update((p, t) for p, t in block.file_types.items() if p not in seen)
            seen.update(files)
    return tuple(groups), types


def _paths(entries: Iterable[Path]) -> tuple[Path, ...]:
    return tuple(dict.fromkeys(entries))


def _expand(
    graph: Graph, selections: Mapping[Ref, PackageSources], context: BuildContext
) -> tuple[list[FileInputs], tuple[str, ...]]:
    blocks = []
    origins: dict[str, Ref] = {}
    for ref, package in selections.items():
        expanded, defines = package.expand(ref, graph.options(ref), context)
        blocks.extend(expanded)
        for definition in defines:
            origins.setdefault(definition, ref)
    return blocks, _merge_defines(origins)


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
    blocks, defines = _expand(graph, selections, context)
    leaves = [block for block in blocks if block.blackbox]
    hidden = _paths(p for block in leaves for p in block.files)
    groups, file_types = _groups(blocks)
    files, packages = order_files(
        groups,
        set(hidden).union(p for block in leaves for p in block.vlibs),
        sort_packages=selections[root].manifest.sort_packages,
    )
    libraries = _paths(p for block in blocks for p in block.vlibs)
    selected = selections[root]
    return SourceList(
        files=files,
        file_types=file_types,
        hooks={
            phase: tuple(
                selected.manifest.scripts[name].resolve(name, selected.root) for name in names
            )
            for phase, names in selected.configuration.definition.hooks.items()
        },
        groups=groups,
        package_files=packages,
        target=selected.configuration.name,
        tops=(selected.fixed_top,)
        if selected.fixed_top is not None
        else tuple(selected.configuration.definition.tops or ()),
        context=context,
        tools=selected.configuration.definition.tools,
        defines=defines,
        macros=macros,
        incdirs=_paths(p for block in blocks for p in block.incdirs),
        vlibs=libraries,
        blackbox_files=hidden,
        blackbox_vlibs=_paths(p for block in leaves for p in block.vlibs),
        blackbox_incdirs=_paths(p for block in leaves for p in block.incdirs),
        excluded_files=_excluded(blocks, files, libraries),
    )
