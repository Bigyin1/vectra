"""Put active SystemVerilog packages first within each File Set."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from functools import cached_property
from itertools import groupby
from typing import TYPE_CHECKING

import networkx as nx  # type: ignore[import-untyped]

from vectra.api.diagnostics import source_location
from vectra.api.errors import InvalidPackage

from . import debug
from .compilation import syntax_members
from .diagnostics import RtlDiagnostic
from .driver import compile_sources
from .timing import timed

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator
    from pathlib import Path

    from pyslang import SourceLocation
    from pyslang.ast import InstanceBodySymbol, PackageSymbol
    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        ModuleDeclarationSyntax,
        NameSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

    from ..model import SourceList
    from .compilation import CompiledInputs, InputLocation


class _PackageUses:
    """Collect active package uses, ignoring names shadowed by a local class."""

    def __init__(self, compiled: CompiledInputs, packages: Collection[str]) -> None:
        self.model = compiled.model
        self.packages = packages
        self.uses: list[tuple[Token, NameSyntax | None]] = []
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
            for token, qualifier in self.uses:
                if token.valueText not in self.packages:
                    continue
                if qualifier is not None and self._class_name(node, qualifier):
                    continue
                yield token, "qualified use" if qualifier is not None else "import"
            self.uses.clear()

    @cached_property
    def _instances(self) -> dict[SyntaxNode, InstanceBodySymbol]:
        from pyslang.ast import SymbolKind

        instances: dict[SyntaxNode, InstanceBodySymbol] = {}

        def record(body: InstanceBodySymbol) -> None:
            instances.setdefault(body.syntax, body)

        self.model.getRoot().visit(lookup_table={SymbolKind.InstanceBody: record})
        return instances

    def _class_name(self, member: SyntaxNode, qualifier: NameSyntax) -> bool:
        """Resolve possible imports and typedefs at the use, before adding a package edge."""
        from pyslang.ast import (
            ASTContext,
            Lookup,
            LookupFlags,
            LookupLocation,
            LookupResult,
            SymbolKind,
            Type,
        )
        from pyslang.syntax import SyntaxKind

        scope: PackageSymbol | InstanceBodySymbol | None
        if member.kind == SyntaxKind.PackageDeclaration:
            scope = self.model.getPackage(member.header.name.valueText)
        else:
            scope = self._instances.get(member)
        if scope is None:
            return False
        # Keep lookup diagnostics local. A package name alone is not a class reference.
        result = LookupResult()
        context = ASTContext(scope, LookupLocation.sourceOrdered)
        Lookup.name(qualifier, context, LookupFlags.NoUndeclaredError, result)
        symbol = result.found
        return (isinstance(symbol, Type) and symbol.isClass) or (
            symbol is not None and symbol.kind == SymbolKind.GenericClassDef
        )

    def add_class(self, node: ClassDeclarationSyntax) -> None:
        self.classes[node.name.valueText].add(node.parent)

    def add_import(self, node: PackageImportItemSyntax) -> None:
        from pyslang.syntax import SyntaxKind

        if node.parent.kind == SyntaxKind.PackageImportDeclaration:
            self.uses.append((node.package, None))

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
        self.uses.append((token, node.left))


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

    members = tuple(_design_members(compiled))
    pending = {
        node.header.name.valueText: node.header.name.location
        for node in members
        if node.kind == SyntaxKind.PackageDeclaration
    }
    active = _PackageUses(compiled, pending)
    for member in members:
        if member.kind == SyntaxKind.PackageDeclaration:
            pending.pop(member.header.name.valueText, None)
        if not pending:
            break
        for token, use in active.collect((member,)):
            if declaration := pending.get(token.valueText):
                yield token, use, declaration


def forward_references(compiled: CompiledInputs) -> Iterator[RtlDiagnostic]:
    """Report the first premature use of each package per input."""
    reported: set[tuple[Path, str]] = set()
    for token, use, declaration in _early_uses(compiled):
        used = compiled.location(token.location)
        declared = compiled.location(declaration)
        if used and declared and (used.owner, token.valueText) not in reported:
            reported.add((used.owner, token.valueText))
            component, origin = compiled.ownership.lookup(used.owner)
            yield RtlDiagnostic(
                "order_errors",
                "EarlyPackageUse",
                f"{use} of package '{token.valueText}' before its declaration",
                file=str(used.path),
                line=used.line,
                component=component,
                origin=origin,
                hint=declared.move_before(used, "declaration"),
                rendered=_order_hint(token.valueText, use, used, declared),
            )


def _order_hint(name: str, use: str, used: InputLocation, declared: InputLocation) -> str:
    location = (
        f"{used.describe()}: {use} of package '{name}' before its declaration "
        f"at {declared.describe()}."
    )
    return f"{location} {declared.move_before(used, 'declaration')}"


def _dependencies(
    compiled: CompiledInputs, packages: dict[Path, list[ModuleDeclarationSyntax]]
) -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_nodes_from(packages)
    providers = {
        node.header.name.valueText: path for path, nodes in packages.items() for node in nodes
    }
    for path, nodes in packages.items():
        for token, use in _PackageUses(compiled, providers).collect(nodes):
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
    if len(packages) > 1:
        with timed("dependency_graph"):
            graph = _dependencies(compiled, packages)
        positions = {path: i for i, path in enumerate(packages)}
        try:
            yield from nx.lexicographical_topological_sort(graph, key=positions.__getitem__)
        except nx.NetworkXUnfeasible as error:
            cycle = "\n".join(graph.edges[a, b]["reason"] for a, b in nx.find_cycle(graph))
            raise InvalidPackage(
                f"Cycle in package order\n{cycle}\n"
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


def active_packages(sources: SourceList, compiled: CompiledInputs) -> SourceList:
    """Reflect declarations active in the actual order, including textual includes."""
    active = _declarations(compiled)
    return replace(sources, package_files=tuple(p for p in sources.files if p in active))


def prepare_packages(
    sources: SourceList, groups: dict[Path, int]
) -> tuple[SourceList, CompiledInputs, CompiledInputs]:
    """Order by package edges alone. Return both parses for optional diagnostics."""
    with timed("initial_compile"):
        original = compile_sources(sources)
    with timed("package_order"):
        result = _ordered_sources(sources, original, groups)
    debug.package_moves(sources.files, result)
    if result.files == sources.files:
        return result, original, original

    with timed("recompile"):
        final = compile_sources(result, original)
        return active_packages(result, final), original, final
