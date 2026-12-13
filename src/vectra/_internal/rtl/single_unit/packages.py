"""Put active SystemVerilog packages first within each add entry."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from itertools import groupby
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.errors import InvalidPackage
from ...log_sections import source_location
from . import debug
from .compiler import compilation_errors, compile_sources, syntax_members
from .snapshot import verify_package_order

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        ModuleDeclarationSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs


class _PackageUses:
    """Collect active package uses, ignoring names shadowed by a local class."""

    def __init__(self) -> None:
        self.uses: list[tuple[Token, str]] = []
        self.classes: dict[str, set[SyntaxNode]] = defaultdict(set)

    def add_class(self, node: ClassDeclarationSyntax) -> None:
        self.classes[node.name.valueText].add(node.parent)

    def add_import(self, node: PackageImportItemSyntax) -> None:
        from pyslang.syntax import SyntaxKind

        if node.parent.kind == SyntaxKind.PackageImportDeclaration:
            self.uses.append((node.package, "import"))

    def add_scope(self, node: ScopedNameSyntax) -> None:
        from pyslang.parsing import TokenKind
        from pyslang.syntax import SyntaxKind

        if (
            node.separator.kind != TokenKind.DoubleColon
            or node.left.kind != SyntaxKind.IdentifierName
        ):
            return
        token = node.left.identifier
        if scopes := self.classes.get(token.valueText):
            parent = node.parent
            while parent is not None:
                if parent in scopes:
                    return
                parent = parent.parent
        self.uses.append((token, "qualified use"))


def _declarations(compiled: CompiledInputs) -> dict[Path, list[ModuleDeclarationSyntax]]:
    """Index active package declarations by their primary input, including textual includes."""
    from pyslang.syntax import SyntaxKind

    declarations: dict[Path, list[ModuleDeclarationSyntax]] = defaultdict(list)
    for tree in compiled.model.getSyntaxTrees():
        if tree.isLibraryUnit:
            continue
        for member in syntax_members(tree):
            if member.kind != SyntaxKind.PackageDeclaration:
                continue
            if location := compiled.location(member.header.name.location):
                declarations[location.owner].append(member)
    return declarations


def _dependencies(
    compiled: CompiledInputs, packages: dict[Path, list[ModuleDeclarationSyntax]]
) -> nx.DiGraph:
    from pyslang.syntax import SyntaxKind

    graph = nx.DiGraph()
    graph.add_nodes_from(packages)
    providers = {
        node.header.name.valueText: path for path, nodes in packages.items() for node in nodes
    }
    for path, nodes in packages.items():
        active = _PackageUses()
        for node in nodes:
            node.visit(
                lookup_table={
                    SyntaxKind.PackageImportItem: active.add_import,
                    SyntaxKind.ScopedName: active.add_scope,
                    SyntaxKind.ClassDeclaration: active.add_class,
                }
            )
        for token, use in active.uses:
            provider = providers.get(token.valueText)
            if provider is None or provider == path or graph.has_edge(provider, path):
                continue
            location = compiled.location(token.location)
            where = location.describe() if location else source_location(path)
            graph.add_edge(
                provider,
                path,
                reason=f"package {token.valueText} must precede its {use} at {where}",
            )
    return graph


def _group_order(
    files: tuple[Path, ...],
    declarations: dict[Path, list[ModuleDeclarationSyntax]],
    compiled: CompiledInputs,
) -> Iterator[Path]:
    packages = {path: declarations[path] for path in files if path in declarations}
    ordinary = [path for path in files if path not in packages]
    if packages and ordinary:
        debug.constraints(files, ((path, ordinary[0], "package files first") for path in packages))
    if len(packages) > 1:
        graph = _dependencies(compiled, packages)
        debug.constraints(files, graph.edges(data="reason"))
        positions = {path: i for i, path in enumerate(packages)}
        try:
            yield from nx.lexicographical_topological_sort(graph, key=positions.__getitem__)
        except nx.NetworkXUnfeasible as error:
            cycle = "\n".join(graph.edges[a, b]["reason"] for a, b in nx.find_cycle(graph))
            raise InvalidPackage(
                f"Cycle in single-unit order\n{cycle}\nCheck the package dependencies."
            ) from error
    else:
        yield from packages
    yield from ordinary


def _ordered_sources(
    sources: SourceList, compiled: CompiledInputs, groups: dict[Path, int]
) -> SourceList:
    declarations = _declarations(compiled)
    ordered: list[Path] = []
    for group, paths in groupby(sources.files, key=groups.get):
        if group is None:
            ordered.extend(paths)
        else:
            ordered.extend(_group_order(tuple(paths), declarations, compiled))
    return replace(
        sources, files=tuple(ordered), package_files=tuple(p for p in ordered if p in declarations)
    )


def prepare_packages(
    sources: SourceList, groups: dict[Path, int]
) -> tuple[SourceList, CompiledInputs, tuple[str, ...] | None]:
    """Enforce safe package moves independently of compiler diagnostics."""
    original = compile_sources(sources)
    result = _ordered_sources(sources, original, groups)
    if result.files == sources.files:
        return result, original, None

    debug.changes(sources.files, result.files)
    baseline = compilation_errors(original, sources, report_omissions=False)
    final = compile_sources(result, original)
    # Force elaboration before comparing instance counts. Even a failed
    # compilation can reveal a preprocessor branch changed by the move.
    errors = compilation_errors(final, result)
    verify_package_order(original, final, repairing=bool(baseline or errors))
    return result, final, errors
