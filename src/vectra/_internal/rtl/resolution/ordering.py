"""Order compiled package files within each File Set, without preprocessing RTL."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import replace
from itertools import groupby
from pathlib import Path

from ...errors import InvalidPackage
from ..model import HDL_TYPES, SourceList, SourceOrderBlock

log = logging.getLogger("vectra.rtl.ordering")

_SKIP = re.compile(
    rb'`define\b(?:\\\r?\n|[^\n])*|//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\])*"', re.DOTALL
)
_NAME = rb"(?:[a-zA-Z_][\w$]*|\\\S+)"
_DECL = re.compile(rb"\bpackage\s+(?:(?:automatic|static)\s+)?(" + _NAME + rb")\s*;")
_IMPORT = re.compile(rb"\bimport\s+([^;]+);")
_PROVIDER = re.compile(rb"(?:^|,)\s*(" + _NAME + rb")\s*::")
_END = re.compile(rb"\bendpackage\b")


def _scan(path: Path, *, imports_needed: bool) -> tuple[list[bytes], set[bytes]]:
    try:
        text = path.read_bytes()
    except OSError as error:
        raise InvalidPackage(f"Cannot read RTL input {path}: {error}") from error
    if b"package" not in text:
        return [], set()
    text = _SKIP.sub(b" ", text)
    names: list[bytes] = []
    imports: set[bytes] = set()
    for declaration in _DECL.finditer(text):
        names.append(declaration[1])
        if not imports_needed:
            continue
        start = declaration.end()
        end = _END.search(text, start)
        for statement in _IMPORT.finditer(text, start, end.start() if end else len(text)):
            imports.update(_PROVIDER.findall(statement[1]))
    return names, imports


def _ordered(
    group: tuple[Path, ...], fileset: str, packages: dict[Path, tuple[list[bytes], set[bytes]]]
) -> list[Path]:
    if len(packages) == 1:
        return [*packages, *(path for path in group if path not in packages)]

    import networkx as nx  # type: ignore[import-untyped]

    owners: dict[bytes, Path] = {}
    graph = nx.DiGraph()
    graph.add_nodes_from(packages)
    for path, (names, _) in packages.items():
        for name in names:
            previous = owners.setdefault(name, path)
            if previous != path:
                log.warning(
                    "Duplicate package %s in %s and %s. Keeping File Set %s in declared order.",
                    name.decode(errors="replace"),
                    previous,
                    path,
                    fileset,
                )
                return list(group)
    graph.add_edges_from(
        (owners[name], path)
        for path, (_, imports) in packages.items()
        for name in imports
        if name in owners and owners[name] != path
    )
    positions = {path: i for i, path in enumerate(packages)}
    try:
        ordered = list(nx.lexicographical_topological_sort(graph, key=positions.__getitem__))
    except nx.NetworkXUnfeasible:
        cycle = " -> ".join(str(a) for a, _ in nx.find_cycle(graph))
        log.warning(
            "Package import cycle in %s. Keeping File Set %s in declared order.",
            cycle,
            fileset,
        )
        return list(group)
    return ordered + [path for path in group if path not in packages]


def order_files(
    groups: tuple[SourceOrderBlock, ...],
    hidden: set[Path],
    *,
    file_types: Mapping[Path, str],
    sort_packages: bool,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Index declarations even when preserving manual order."""
    files: list[Path] = []
    inventory: list[Path] = []
    for block in groups:
        group = block.files
        hdl = tuple(p for p in group if p not in file_types or file_types[p] in HDL_TYPES)
        packages = {}
        for path in hdl:
            if hidden and (path in hidden or not hidden.isdisjoint(path.parents)):
                continue
            names, imports = _scan(path, imports_needed=sort_packages)
            if names:
                packages[path] = (names, imports)
        if sort_packages and packages:
            ordered = iter(_ordered(hdl, block.fileset or "<inputs>", packages))
            # Scripts and constraints retain their original positions.
            movable = set(hdl)
            group = tuple(next(ordered) if p in movable else p for p in group)
        files.extend(group)
        inventory.extend(path for path in group if path in packages)
    return tuple(files), tuple(inventory)


def sort_packages(sources: SourceList) -> SourceList:
    """Reorder an existing list, respecting subsets and the current tie order."""
    owners = {path: block for block in sources.groups for path in block.files}
    groups = tuple(
        SourceOrderBlock(tuple(paths), block.fileset if block else "")
        for block, paths in groupby(sources.files, key=owners.get)
    )
    files, packages = order_files(
        groups, set(sources.blackbox_files), file_types=sources.file_types, sort_packages=True
    )
    return replace(sources, files=files, package_files=packages)
