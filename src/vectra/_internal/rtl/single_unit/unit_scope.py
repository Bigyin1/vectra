"""Find direct references to declarations shared across a compilation unit."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import SourceLocation
    from pyslang.ast import CallExpression, Symbol

    from .compiler import CompiledInputs
    from .macros import MacroLocation

log = logging.getLogger("vectra.api.single_unit")


class UnitReferences:
    """Collect file pairs by bound symbol, without matching names across scopes."""

    def __init__(self, compiled: CompiledInputs) -> None:
        from pyslang.ast import ExpressionKind, SymbolKind

        self.compiled = compiled
        self.providers: dict[Symbol, Symbol] = {}
        self.edges: dict[tuple[Path, Path], tuple[MacroLocation, MacroLocation, str]] = {}
        self.limitation: tuple[MacroLocation, str] | None = None
        for unit in compiled.model.getCompilationUnits():
            for member in unit:
                self._register(member)
        if self.providers:
            compiled.model.getRoot().visit(
                lookup_table={
                    SymbolKind.Variable: self._typed,
                    SymbolKind.ClassProperty: self._typed,
                    SymbolKind.FormalArgument: self._typed,
                    ExpressionKind.Call: self._call,
                }
            )

    def _register(self, member: Symbol) -> None:
        from pyslang.ast import SymbolKind

        if member.kind in {SymbolKind.ExplicitImport, SymbolKind.WildcardImport}:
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

    def _typed(self, symbol: Symbol) -> None:
        from pyslang.syntax import SyntaxKind

        declared = symbol.declaredType
        if declared is None:
            return
        target = declared.type
        syntax = declared.typeSyntax
        if (
            target.isError
            and syntax is not None
            and syntax.kind == SyntaxKind.NamedType
            and syntax.name.kind == SyntaxKind.IdentifierName
        ):
            # A class property can lose its type when the typedef follows the class.
            target = symbol.parentScope.compilationUnit.find(syntax.name.identifier.valueText)
        if target in self.providers and target.isType:
            self._link(target, symbol.location)

    def _call(self, call: CallExpression) -> None:
        if not call.isSystemCall and (provider := self.providers.get(call.subroutine)) is not None:
            self._link(provider, call.sourceRange.start)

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
                "Single-unit ordering may be incomplete for %s at %s:%d. "
                "Check the order manually, especially for testbench code. "
                "List affected files explicitly in sources.yaml.",
                reason,
                location.path,
                location.line,
            )
