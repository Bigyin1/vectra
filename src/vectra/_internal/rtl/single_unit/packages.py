"""Put active SystemVerilog packages first within each add entry."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from itertools import groupby
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from ....api.errors import InvalidPackage
from ...log_sections import source_location
from ..run_report import decisions
from . import debug
from .compiler import compile_sources, syntax_members
from .snapshot import order_warnings

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from pyslang import SourceLocation
    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        ModuleDeclarationSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs, InputLocation


class _PackageUses:
    """Collect active package uses, ignoring names shadowed by a local class."""

    def __init__(self) -> None:
        self.uses: list[tuple[Token, str]] = []
        self.classes: dict[str, set[SyntaxNode]] = defaultdict(set)

    def collect(self, nodes: Iterable[SyntaxNode]) -> Iterator[tuple[Token, str]]:
        from pyslang.syntax import SyntaxKind

        for node in nodes:
            node.visit(
                lookup_table={
                    SyntaxKind.PackageImportItem: self.add_import,
                    SyntaxKind.ScopedName: self.add_scope,
                    SyntaxKind.ClassDeclaration: self.add_class,
                }
            )
            yield from self.uses
            self.uses.clear()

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


def _design_members(compiled: CompiledInputs) -> Iterator[SyntaxNode]:
    for tree in compiled.model.getSyntaxTrees():
        if not tree.isLibraryUnit:
            yield from syntax_members(tree)


def _declarations(compiled: CompiledInputs) -> dict[Path, list[ModuleDeclarationSyntax]]:
    """Index active package declarations by their primary input, including textual includes."""
    from pyslang.syntax import SyntaxKind

    declarations: dict[Path, list[ModuleDeclarationSyntax]] = defaultdict(list)
    for member in _design_members(compiled):
        if member.kind != SyntaxKind.PackageDeclaration:
            continue
        if location := compiled.location(member.header.name.location):
            declarations[location.owner].append(member)
    return declarations


def _early_uses(compiled: CompiledInputs) -> Iterator[tuple[Token, str, SourceLocation]]:
    """Check all consumers in compilation order, including manually placed headers."""
    from pyslang.syntax import SyntaxKind

    pending = {
        node.header.name.valueText: node.header.name.location
        for nodes in _declarations(compiled).values()
        for node in nodes
    }
    active = _PackageUses()
    for member in _design_members(compiled):
        if member.kind == SyntaxKind.PackageDeclaration:
            pending.pop(member.header.name.valueText, None)
        if not pending:
            break
        for token, use in active.collect((member,)):
            if declaration := pending.get(token.valueText):
                yield token, use, declaration


def forward_references(compiled: CompiledInputs) -> Iterator[str]:
    """Report the first premature use of each package per input."""
    reported: set[tuple[Path, str]] = set()
    for token, use, declaration in _early_uses(compiled):
        used = compiled.location(token.location)
        declared = compiled.location(declaration)
        if used and declared and (used.owner, token.valueText) not in reported:
            reported.add((used.owner, token.valueText))
            yield _order_hint(token.valueText, use, used, declared)


def _order_hint(name: str, use: str, used: InputLocation, declared: InputLocation) -> str:
    location = (
        f"{used.describe()}: {use} of package '{name}' before its declaration "
        f"at {declared.describe()}."
    )
    if used.owner == declared.owner:
        return (
            f"{location} Move the declaration or its include before the use "
            f"in {source_location(used.owner)}."
        )
    return (
        f"{location} In sources.yaml, place {source_location(declared.owner)} "
        f"before {source_location(used.owner)} in add, or reorder their groups."
    )


def _dependencies(
    compiled: CompiledInputs, packages: dict[Path, list[ModuleDeclarationSyntax]]
) -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_nodes_from(packages)
    providers = {
        node.header.name.valueText: path for path, nodes in packages.items() for node in nodes
    }
    for path, nodes in packages.items():
        for token, use in _PackageUses().collect(nodes):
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
                f"Cycle in single-unit order\n{cycle}\n"
                "Break the package dependency cycle or split files containing multiple packages."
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
) -> tuple[SourceList, CompiledInputs, tuple[str, ...]]:
    """Order by package edges alone. Report side effects after the move."""
    original = compile_sources(sources)
    result = _ordered_sources(sources, original, groups)
    if result.files == sources.files:
        return result, original, ()

    debug.changes(sources.files, result.files)
    final = compile_sources(result, original)
    warnings = tuple(order_warnings(original, final))
    if warnings:
        warnings += ("List order-sensitive files explicitly in sources.yaml before their users.",)
    if trace := decisions.get():
        trace.order_warnings = warnings
    return result, final, warnings
