"""Diagnose references to packages declared later in the compilation unit."""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property
from typing import TYPE_CHECKING

from .compilation import syntax_members
from .diagnostics import RtlDiagnostic

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator
    from pathlib import Path

    from pyslang import SourceLocation
    from pyslang.ast import InstanceBodySymbol, PackageSymbol
    from pyslang.parsing import Token
    from pyslang.syntax import (
        ClassDeclarationSyntax,
        NameSyntax,
        PackageImportItemSyntax,
        ScopedNameSyntax,
        SyntaxNode,
    )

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
