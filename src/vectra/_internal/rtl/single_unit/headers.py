"""Discover header inputs and distinguish textual includes from standalone inputs."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import replace
from itertools import chain
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ....api.rtl import SourceOrderBlock
from ...log_sections import source_location
from ..manifest import HEADER_SUFFIXES
from ..syntax import package_names
from .debug import listing, log, preview
from .macros import scan_macros

if TYPE_CHECKING:
    from pathlib import Path

    from ....api.config import SingleUnitOptions
    from ....api.rtl import SourceList
    from .compiler import CompiledInputs, OrderingTrials
    from .macros import MacroInventory


def source_blocks(sources: SourceList) -> tuple[SourceOrderBlock, ...]:
    if not sources._order:
        return (SourceOrderBlock(sources.files, sources.files),)
    owners = {path: index for index, block in enumerate(sources._order) for path in block.files}
    groups: dict[int, list[Path]] = defaultdict(list)
    for path in sources.files:
        groups[owners.get(path, len(sources._order))].append(path)
    blocks = [
        replace(block, files=tuple(groups.get(index, ())))
        for index, block in enumerate(sources._order)
        if index in groups or block.header_searches
    ]
    if unknown := groups.get(len(sources._order)):
        blocks.append(SourceOrderBlock(tuple(unknown), tuple(unknown)))
    return tuple(blocks)


def with_order(sources: SourceList, ordered: tuple[Path, ...]) -> SourceList:
    packages = frozenset(sources.package_files)
    return replace(
        sources, files=ordered, package_files=tuple(path for path in ordered if path in packages)
    )


def active_includes(compilation: CompiledInputs) -> set[Path]:
    return {path for _, path in compilation.header_paths(active_only=True)}


def _possible_include_only(
    sources: SourceList, compilation: CompiledInputs, options: SingleUnitOptions
) -> set[Path]:
    if not sources._order:
        return set()
    candidates = {
        path
        for block in source_blocks(sources)
        if block.full_order(options)
        for path in set(block.files) - set(block.explicit)
        if path.suffix in HEADER_SUFFIXES
    }
    if not candidates:
        return set()
    # Follow real include attempts, including guarded headers that appeared
    # earlier as primary inputs. A cycle without a retained root is not evidence.
    edges: dict[Path, set[Path]] = defaultdict(set)
    reached: set[Path] = set()
    for owner, header in compilation.header_paths(active_only=False):
        if header in candidates:
            edges[owner].add(header)
            reached.add(header)
    pending = edges.keys() - reached
    included: set[Path] = set()
    while pending:
        children = edges.pop(pending.pop(), set()) - included
        included.update(children)
        pending.update(children)
    return included


def _without_headers(sources: SourceList, headers: set[Path]) -> SourceList:
    return with_order(sources, tuple(path for path in sources.files if path not in headers))


def resolve_header_roles(
    sources: SourceList, original: CompiledInputs, trials: OrderingTrials
) -> tuple[SourceList, CompiledInputs]:
    candidates = _possible_include_only(sources, original, trials.options)
    if not candidates:
        return sources, original
    # A primary header's guard can hide its later textual inclusion in the
    # original compilation. Probe with the probable duplicates removed.
    if log.isEnabledFor(logging.DEBUG):
        listing("Testing standalone headers for textual inclusion", sorted(candidates))
    reduced = _without_headers(sources, candidates)
    trial = trials.retry(reduced, original, "checking textual includes")
    included = candidates & active_includes(trial)
    if log.isEnabledFor(logging.DEBUG):
        listing("Textually included headers", sorted(included))
        listing("Retained standalone headers", sorted(candidates - included))
    if included == candidates:
        return reduced, trial
    if not included:
        return sources, original
    reduced = _without_headers(sources, included)
    return reduced, trials.retry(reduced, trial, "confirming standalone headers")


def discover_headers(
    sources: SourceList, options: SingleUnitOptions | None = None
) -> tuple[SourceList, dict[Path, int]]:
    searches = {
        index: block.header_searches
        for index, block in enumerate(source_blocks(sources))
        if block.header_searches and (options is None or block.search_headers(options))
    }
    if not searches:
        return sources, {}

    incdirs = dict.fromkeys(sources.incdirs)
    owned = set(sources.files) | set(sources.excluded_files)
    omitted = {path for group in sources._omitted_filesets for path in group.files} - owned
    omitted_dirs = {path for group in sources._omitted_filesets for path in group.directories}
    # Search libraries are not implicit providers of standalone headers.
    library_dirs = {path for path in sources.vlibs if path.is_dir()}
    omitted_dirs.update(library_dirs)
    omitted.update(set(sources.vlibs) - library_dirs - owned)
    candidates: dict[Path, int] = {}
    for index, group in searches.items():
        headers = chain.from_iterable(search.files(omitted, omitted_dirs) for search in group)
        for directory, path in headers:
            incdirs[directory] = None
            if path not in owned:
                candidates.setdefault(path, index)
    if log.isEnabledFor(logging.DEBUG):
        log.debug("Header discovery: candidates=%d", len(candidates))
        listing("Effective include directories", incdirs)
    return replace(sources, incdirs=tuple(incdirs)), candidates


def _required_headers(
    sources: SourceList,
    compilation: CompiledInputs,
    inventory: MacroInventory,
    candidates: tuple[Path, ...],
) -> set[Path]:
    if not candidates:
        return set()
    macros, packages = _missing_header_symbols(compilation, set(sources.files))
    if log.isEnabledFor(logging.DEBUG):
        log.debug(
            "Standalone header search: candidates=%d missing macros=%s packages=%s",
            len(candidates),
            preview(sorted(macros - inventory.writes.keys())),
            preview(sorted(packages)),
        )
    return _required_macro_headers(sources, candidates, macros - inventory.writes.keys()) | (
        _required_package_headers(candidates, packages)
    )


def _missing_header_symbols(
    compilation: CompiledInputs, target_files: set[Path]
) -> tuple[set[str], set[str]]:
    from pyslang import Diags

    macros: set[str] = set()
    packages: set[str] = set()
    missing = {
        Diags.UnknownDirective: macros,
        Diags.UnknownPackage: packages,
        Diags.UnknownClassOrPackage: packages,
    }
    for item in compilation.model.getAllDiagnostics():
        names = missing.get(item.code)
        if names is None or not item.args:
            continue
        location = compilation.location(item.location)
        if location is not None and location.owner in target_files:
            names.add(str(item.args[0]).removeprefix("`").removeprefix("\\"))
    return macros, packages


def _required_package_headers(candidates: tuple[Path, ...], packages: set[str]) -> set[Path]:
    if not packages:
        return set()
    providers: dict[str, list[Path]] = defaultdict(list)
    for path in candidates:
        for package in packages.intersection(package_names(path)):
            providers[package].append(path)

    required = set()
    for name, (provider, *others) in sorted(providers.items()):
        if others:
            paths = ", ".join(map(source_location, (provider, *others)))
            raise InvalidPackage(
                f"Cannot infer a standalone header for package {name}. "
                f"Multiple possible definitions in {paths}. List the required header explicitly."
            )
        log.debug("Promoting standalone header %s for package %s", source_location(provider), name)
        required.add(provider)
    return required


def _required_macro_headers(
    sources: SourceList, candidates: tuple[Path, ...], missing: set[str]
) -> set[Path]:
    if not missing:
        return set()
    inventory = scan_macros(replace(sources, files=candidates))
    required = set()
    for name in sorted(missing):
        writes = inventory.writes.get(name, ())
        if len(writes) > 1:
            paths = ", ".join(map(source_location, sorted({item.location.path for item in writes})))
            raise InvalidPackage(
                f"Cannot infer a standalone header for macro {name}. "
                f"Multiple possible definitions in {paths}. List the required header explicitly."
            )
        if writes and writes[0].unconditional and writes[0].is_define:
            location = writes[0].location
            line = location.line if location.owner == location.path else 0
            log.debug(
                "Promoting standalone header %s for macro %s",
                source_location(location.owner, line),
                name,
            )
            required.add(location.owner)
    return required


def promote_headers(
    sources: SourceList,
    compilation: CompiledInputs,
    inventory: MacroInventory,
    candidates: dict[Path, int],
) -> SourceList:
    present = set(sources.files)
    available = tuple(path for path in candidates if path not in present)
    required = _required_headers(sources, compilation, inventory, available)
    if not required:
        return sources
    by_block: dict[int, list[Path]] = defaultdict(list)
    for path in sorted(required):
        by_block[candidates[path]].append(path)
    blocks = tuple(
        replace(block, files=(*by_block[index], *block.files))
        for index, block in enumerate(source_blocks(sources))
    )
    files = tuple(path for block in blocks for path in block.files)
    packages = tuple(path for path in required if package_names(path))
    return with_order(
        replace(sources, _order=blocks, package_files=(*sources.package_files, *packages)), files
    )
