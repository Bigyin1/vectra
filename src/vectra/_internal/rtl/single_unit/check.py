"""Separate package ordering warnings from explicit single-unit checks."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from pyslang import Diags, DiagSubsystem
from pyslang.ast import VisitAction
from pyslang.parsing import Token, TriviaKind
from pyslang.syntax import SyntaxKind

from ....api.errors import InvalidPackage
from ...log_sections import display_errors
from .compiler import compilation_errors, format_diagnostics
from .diagnostics import Group, RtlDiagnostic, SlangReport, compiler_issue
from .snapshot import order_warnings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang import Diagnostic, SourceLocation

    from ....api.rtl import SourceList, _TopScope
    from .compiler import CompiledInputs, InputLocation


def _input_issue(item: Diagnostic) -> bool:
    return item.code.getSubsystem() == DiagSubsystem.Preprocessor or item.code in {
        Diags.UnknownPackage,
        Diags.UnknownClassOrPackage,
        Diags.UnknownModule,
        Diags.DuplicateDefinition,
        Diags.UsedBeforeDeclared,
        Diags.MissingTimeScale,
        Diags.MismatchedTimeScales,
        Diags.InvalidTopModule,
    }


class _MacroHints:
    """Pair unknown calls with the first later definition in preprocessor order."""

    def __init__(self, compiled: CompiledInputs, unknown: set[SourceLocation]) -> None:
        self.compiled = compiled
        self.unknown = unknown
        self.pending: dict[str, list[SourceLocation]] = defaultdict(list)
        self.hints: dict[SourceLocation, str] = {}

    def visit(self, node: object) -> VisitAction | None:
        if isinstance(node, Token):
            self._scan(node)
            if len(self.hints) == len(self.unknown):
                return VisitAction.Interrupt
        return None

    def _scan(self, token: Token) -> None:
        for item in token.trivia:
            if item.kind != TriviaKind.Directive:
                continue
            directive = item.syntax()
            if directive.kind == SyntaxKind.MacroUsage:
                self._use(directive.getFirstToken())
            elif directive.kind == SyntaxKind.DefineDirective:
                self._define(directive.name)

    def _use(self, token: Token) -> None:
        if token.location in self.unknown:
            self.pending[token.rawText].append(token.location)

    def _define(self, token: Token) -> None:
        name = "`" + token.valueText
        for location in self.pending.pop(name, []):
            used = self.compiled.location(location)
            defined = self.compiled.location(token.location)
            if used and defined:
                self.hints[location] = (
                    f"note: {name} is defined later at {defined.describe()}. "
                    f"{defined.move_before(used, 'definition')}"
                )


def _macro_hints(compiled: CompiledInputs, errors: list[Diagnostic]) -> dict[SourceLocation, str]:
    unknown = {item.location for item in errors if item.code == Diags.UnknownDirective}
    if not unknown:
        return {}

    hints: dict[SourceLocation, str] = {}
    for tree in compiled.model.getSyntaxTrees():
        if not tree.isLibraryUnit:
            macros = _MacroHints(compiled, unknown)
            tree.root.visit(macros.visit)
            hints.update(macros.hints)
    return hints


def _unknown_macros(compiled: CompiledInputs) -> dict[tuple[str, InputLocation], Diagnostic]:
    return {
        (str(item.args[0]), location): item
        for item in compiled.model.getParseDiagnostics()
        if item.code == Diags.UnknownDirective and (location := compiled.location(item.location))
    }


def new_macro_warnings(before: CompiledInputs, after: CompiledInputs) -> Iterator[RtlDiagnostic]:
    missing = _unknown_macros(after)
    if not missing:
        return
    previous = _unknown_macros(before)
    new = {key: item for key, item in missing.items() if key not in previous}
    hints = _macro_hints(after, list(new.values()))
    for (name, location), item in new.items():
        message = f"{name} became undefined after package sorting."
        hint = hints.get(item.location)
        component, origin = after.ownership.lookup(location.owner)
        yield RtlDiagnostic(
            "order_warnings",
            "MacroBecameUndefined",
            message,
            file=str(location.path),
            line=location.line,
            component=component,
            origin=origin,
            hint=hint,
            rendered=f"{location.describe()}: {message}" + (f"\n{hint}" if hint else ""),
        )


def sorting_warnings(
    before: CompiledInputs, after: CompiledInputs, early: tuple[RtlDiagnostic, ...]
) -> Iterator[RtlDiagnostic]:
    """Collect all package move warnings for both the console and the report."""
    if before is after:
        return
    changes = tuple(order_warnings(before, after))
    if changes:
        yield from changes
        advice = (
            "The final order still has early package uses. Check conditional imports "
            "and place shared macro definitions in an earlier File Set in sources.yaml."
            if early
            else "Use separate File Sets in sources.yaml to order these inputs explicitly."
        )
        yield RtlDiagnostic("order_warnings", "PackageOrderAdvice", advice)
    yield from new_macro_warnings(before, after)


def _issues(
    compiled: CompiledInputs, items: list[Diagnostic], group: Group
) -> Iterator[RtlDiagnostic]:
    hints = _macro_hints(compiled, items) if group == "order_errors" else {}
    for item, text in format_diagnostics(compiled.driver, items, hints=hints):
        yield compiler_issue(compiled, item, group, rendered=text, hint=hints.get(item.location))


def check_messages(compiled: CompiledInputs) -> Iterator[RtlDiagnostic]:
    errors = compilation_errors(compiled)
    yield from _issues(compiled, [e for e in errors if _input_issue(e)], "order_errors")
    yield from _issues(compiled, [e for e in errors if not _input_issue(e)], "design_errors")
    if not compiled.sources.slang.warnings:
        return
    warnings = [
        item
        for item in compiled.model.getAllDiagnostics()
        if not item.isError() and item.code != Diags.DuplicateDefinition
    ]
    yield from _issues(compiled, [w for w in warnings if _input_issue(w)], "order_warnings")
    yield from _issues(compiled, [w for w in warnings if not _input_issue(w)], "design_warnings")


def _owns_declaration(local: set[Path], owners: set[Path] | None) -> bool:
    if not owners:
        return False
    if not owners.isdisjoint(local):
        return True
    # Flows may replace paths with symlinks before checking a prepared list.
    resolved = {path.resolve() for path in owners}
    return any(path.resolve() in resolved for path in local)


def _missing_tops(
    compiled: CompiledInputs, scope: _TopScope, active: dict[str, set[Path]]
) -> list[str]:
    sources = compiled.sources
    names = sources.tops if scope.tops is None else scope.tops
    local = set(scope.files)
    return [repr(name) for name in names if not _owns_declaration(local, active.get(name))]


def top_errors(compiled: CompiledInputs, *, strict: bool) -> tuple[RtlDiagnostic, ...]:
    """Check active local declarations. Only explicit checks require elaborated roots."""
    from ....api.rtl import _TopScope

    sources = compiled.sources
    scopes = sources._top_scopes or (_TopScope(None, sources.target, sources.files),)
    requested = set(sources.tops)
    for scope in scopes:
        requested.update(scope.tops or ())
    active = compiled.top_declarations(requested) if requested else {}
    errors = []
    for scope in scopes:
        if missing := _missing_tops(compiled, scope, active):
            owner = f" of {scope.component}" if scope.component else ""
            errors.append(
                RtlDiagnostic(
                    "order_errors",
                    "MissingTop",
                    f"No RTL declarations for {', '.join(missing)} "
                    f"in target {scope.target!r}{owner}. "
                    "Check the selected files, includes and defines in sources.yaml. "
                    "Tops must come from local inputs, outside vlibs.",
                    component=str(scope.component) if scope.component else None,
                    origin="local" if scope.tops is None else "inherited",
                )
            )
    if strict and not errors:
        roots = {instance.name for instance in compiled.model.getRoot().topInstances}
        if invalid := [repr(name) for name in sources.tops if name not in roots]:
            errors.append(
                RtlDiagnostic(
                    "order_errors",
                    "TopElaboration",
                    f"Cannot elaborate RTL top {', '.join(invalid)}. "
                    "Check for required parameters without defaults.",
                    component=str(compiled.ownership.root) if compiled.ownership.root else None,
                    origin="local",
                )
            )
    return tuple(errors)


def parse_messages(compiled: CompiledInputs) -> Iterator[RtlDiagnostic]:
    """Preserve preprocessing and syntax failures without elaborating implicit roots."""
    items = compiled.model.getParseDiagnostics()
    yield from _issues(compiled, [item for item in items if item.isError()], "order_errors")
    if compiled.sources.slang.warnings:
        yield from _issues(
            compiled, [item for item in items if not item.isError()], "order_warnings"
        )


class InvalidTop(InvalidPackage):
    def __init__(self, report: SlangReport) -> None:
        self.report = report
        super().__init__(display_errors((), report.order_errors))


def require_tops(sources: SourceList, compiled: CompiledInputs, *, strict: bool) -> None:
    if errors := top_errors(compiled, strict=strict):
        issues = errors + sources._order_warnings + tuple(parse_messages(compiled))
        raise InvalidTop(SlangReport(issues))
