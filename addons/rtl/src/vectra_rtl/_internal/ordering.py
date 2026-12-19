"""Order compiled package files within each File Set, without preprocessing RTL."""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from itertools import groupby
from pathlib import Path

from vectra.api.errors import InvalidPackage

from .model import SourceList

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


def prepare_inputs(sources: SourceList, *, sort_packages: bool) -> SourceList:
    """Index package files even when the manifest specifies manual ordering."""
    # A flow may pass a subset or an already sorted list. Only use the layout
    # to recover boundaries, keeping the caller's current files and tie order.
    groups = {path: i for i, block in enumerate(sources._layout.groups) for path in block.files}
    hidden = set(sources.blackbox_files)
    files: list[Path] = []
    inventory: list[Path] = []
    for index, paths in groupby(sources.files, key=groups.get):
        group = tuple(paths)
        packages = {}
        for path in group:
            if path in hidden:
                continue
            names, imports = _scan(path, imports_needed=sort_packages)
            if names:
                packages[path] = (names, imports)
        if sort_packages and packages:
            name = sources._layout.groups[index].fileset if index is not None else "<inputs>"
            group = tuple(_ordered(group, name, packages))
        files.extend(group)
        inventory.extend(path for path in group if path in packages)
    return replace(sources, files=tuple(files), package_files=tuple(inventory))


def sort_packages(sources: SourceList) -> SourceList:
    """Sort packages by import within File Sets. A standalone list forms one File Set."""
    return prepare_inputs(sources, sort_packages=True)
