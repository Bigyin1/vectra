"""Find direct references to declarations shared across a compilation unit."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ...log_sections import source_location

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import SourceLocation
    from pyslang.ast import CallExpression, NamedValueExpression, Symbol
    from pyslang.syntax import SyntaxNode

    from .compiler import CompiledInputs
    from .macros import MacroLocation

log = logging.getLogger("vectra.api.single_unit")


_References = dict[tuple["Path", "Path"], tuple["MacroLocation", "MacroLocation", str]]


class UnitReferences:
    """Collect file pairs by bound symbol, without matching names across scopes."""

    def __init__(self, compiled: CompiledInputs) -> None:
        from pyslang.ast import ExpressionKind, SymbolKind

        self.compiled = compiled
        self.providers: dict[Symbol, Symbol] = {}
        self.imports: dict[tuple[Symbol, str], Symbol] = {}
        self.local_imports: set[tuple[Symbol, str, SyntaxNode]] = set()
        self.edges: _References = {}
        self.import_edges: _References = {}
        self.limitation: tuple[MacroLocation, str] | None = None
        for tree in compiled.model.getSyntaxTrees():
            if tree.isLibraryUnit:
                continue
            for member in compiled.model.getCompilationUnit(tree.root):
                self._register(member)
        if not (self.providers or self.imports):
            return
        visitors = {
            SymbolKind.Variable: self._typed,
            SymbolKind.ClassProperty: self._typed,
            SymbolKind.FormalArgument: self._typed,
            ExpressionKind.Call: self._call,
        }
        if self.imports:
            self.positions = {path: i for i, path in enumerate(compiled.owners.values())}
            visitors.update(
                {
                    SymbolKind.Net: self._typed,
                    SymbolKind.Port: self._typed,
                    SymbolKind.ExplicitImport: self._local_import,
                    SymbolKind.WildcardImport: self._local_import,
                    ExpressionKind.NamedValue: self._value,
                }
            )
        compiled.model.getRoot().visit(lookup_table=visitors)

    def _register(self, member: Symbol) -> None:
        from pyslang.ast import SymbolKind

        if member.kind in {SymbolKind.ExplicitImport, SymbolKind.WildcardImport}:
            self.imports.setdefault((member.package, member.name), member)
            self.note_limit(self.compiled.location(member.location), "a compilation-unit import")
        elif member.kind == SymbolKind.GenericClassDef:
            self.note_limit(self.compiled.location(member.location), "a parameterized class")
        elif member.kind == SymbolKind.ForwardingTypedef:
            self.note_limit(self.compiled.location(member.location), "a forward declaration")
        elif member.kind in {SymbolKind.Subroutine, SymbolKind.TypeAlias}:
            self.providers[member] = member
        elif member.kind == SymbolKind.ClassType and member.firstForwardDecl is None:
            self._register_class(member)

    def _register_class(self, member: Symbol) -> None:
        from pyslang.ast import SymbolKind

        self.providers[member] = member
        for method in member:
            if method.kind == SymbolKind.Subroutine and method.syntax is not None:
                self.providers[method] = member
            elif method.kind == SymbolKind.MethodPrototype:
                self.note_limit(self.compiled.location(method.location), "a method prototype")
        self._link_base(member)

    def _link_base(self, member: Symbol) -> None:
        from pyslang.ast import SymbolKind
        from pyslang.syntax import SyntaxKind

        # A late base class can leave baseClass as an error type without a diagnostic.
        clause = member.syntax.extendsClause
        if clause and clause.baseName.kind == SyntaxKind.IdentifierName:
            base = member.parentScope.find(clause.baseName.identifier.valueText)
            if (
                base is not None
                and base.kind == SymbolKind.ClassType
                and base.firstForwardDecl is None
            ):
                self._link(base, member.location)
                return
        if member.baseClass is not None and member.baseClass.isError:
            self.note_limit(self.compiled.location(member.location), "an unresolved base class")

    def _local_import(self, member: Symbol) -> None:
        from pyslang.syntax import SyntaxKind

        if member.package is None or member.syntax is None:
            return
        scope = member.syntax.parent.parent
        if scope.kind == SyntaxKind.ModuleHeader:
            scope = scope.parent
        if scope.kind != SyntaxKind.CompilationUnit:
            self.local_imports.add((member.package, member.name, scope))

    def _imported(self, symbol: Symbol, name: SyntaxNode | None) -> None:
        """Protect a visible unit import when a different constraint moves its consumer."""
        from pyslang.syntax import SyntaxKind

        if name is None or name.kind != SyntaxKind.IdentifierName:
            return
        package = symbol.declaringPackage
        if package is None:
            return
        provider = self.imports.get((package, symbol.name)) or self.imports.get((package, ""))
        if provider is None or self._locally_visible(name, package, symbol.name):
            return
        before = self.compiled.location(provider.location)
        after = self.compiled.location(name.sourceRange.start)
        if before and after and self.positions[before.owner] < self.positions[after.owner]:
            self.import_edges[before.owner, after.owner] = (
                before,
                after,
                f"import {package.name}::{symbol.name}",
            )

    def _locally_visible(self, node: SyntaxNode, package: Symbol, name: str) -> bool:
        from pyslang.syntax import SyntaxKind

        scope = node.parent
        while scope is not None:
            if scope.kind == SyntaxKind.PackageDeclaration:
                return True
            if any((package, key, scope) in self.local_imports for key in (name, "")):
                return True
            scope = scope.parent
        return False

    def _value(self, expression: NamedValueExpression) -> None:
        self._imported(expression.symbol, expression.syntax)

    def _typed(self, symbol: Symbol) -> None:
        from pyslang.syntax import SyntaxKind

        declared = symbol.declaredType
        if declared is None:
            return
        target = declared.type
        syntax = declared.typeSyntax
        name = syntax.name if syntax is not None and syntax.kind == SyntaxKind.NamedType else None
        if target.isError and name is not None and name.kind == SyntaxKind.IdentifierName:
            # A class property can lose its type when the typedef follows the class.
            target = symbol.parentScope.compilationUnit.find(name.identifier.valueText)
        if target in self.providers and target.isType:
            self._link(target, symbol.location)
        elif self.imports and target is not None:
            self._imported(target, name)

    def _call(self, call: CallExpression) -> None:
        from pyslang.syntax import SyntaxKind

        if call.isSystemCall:
            return
        if (provider := self.providers.get(call.subroutine)) is not None:
            self._link(provider, call.sourceRange.start)
        elif (
            self.imports
            and call.syntax is not None
            and call.syntax.kind == SyntaxKind.InvocationExpression
        ):
            self._imported(call.subroutine, call.syntax.left)

    def _link(self, provider: Symbol, use: SourceLocation) -> None:
        before = self.compiled.location(provider.location)
        after = self.compiled.location(use)
        if before and after and before.owner != after.owner:
            self.edges[before.owner, after.owner] = (before, after, provider.name)

    def note_limit(self, location: MacroLocation | None, reason: str) -> None:
        if location is not None and self.limitation is None:
            self.limitation = location, reason

    def warn_if_incomplete(self) -> None:
        if self.limitation:
            location, reason = self.limitation
            log.warning(
                "Single-unit ordering may be incomplete for %s at %s. "
                "Check the order manually, especially for testbench code. "
                "List affected files explicitly in sources.yaml.",
                reason,
                source_location(location.path, location.line),
            )
