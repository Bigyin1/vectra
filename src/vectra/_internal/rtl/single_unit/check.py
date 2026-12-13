"""Separate package ordering warnings from explicit single-unit checks."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from pyslang import Diags, DiagSubsystem
from pyslang.ast import VisitAction
from pyslang.parsing import Token, TriviaKind
from pyslang.syntax import SyntaxKind

from .compiler import compilation_errors, format_diagnostics
from .packages import forward_references
from .snapshot import order_warnings

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pyslang import Diagnostic, SourceLocation

    from ....api.rtl import SourceList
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


def _new_macro_warnings(before: CompiledInputs, after: CompiledInputs) -> Iterator[str]:
    missing = _unknown_macros(after)
    if not missing:
        return
    previous = _unknown_macros(before)
    new = {key: item for key, item in missing.items() if key not in previous}
    hints = _macro_hints(after, list(new.values()))
    for (name, location), item in new.items():
        message = f"{location.describe()}: {name} became undefined after package sorting."
        if hint := hints.get(item.location):
            message += f"\n{hint}"
        yield message


def sorting_warnings(
    before: CompiledInputs, after: CompiledInputs, *, explicit_check: bool
) -> Iterator[str]:
    """The standalone check reports premature uses and unknown macros as errors."""
    if before is not after:
        changes = tuple(order_warnings(before, after))
        if changes:
            yield from changes
            yield "List order-sensitive files explicitly in sources.yaml before their users."
        if not explicit_check:
            yield from _new_macro_warnings(before, after)
    if not explicit_check:
        yield from forward_references(after)


def _split_messages(
    compiled: CompiledInputs, items: list[Diagnostic]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    inputs: list[Diagnostic] = []
    design: list[Diagnostic] = []
    for item in items:
        if _input_issue(item):
            inputs.append(item)
        else:
            design.append(item)
    messages = format_diagnostics(compiled.driver, inputs, hints=_macro_hints(compiled, inputs))
    return messages, format_diagnostics(compiled.driver, design)


def check_errors(
    compiled: CompiledInputs, sources: SourceList
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Include manual order failures that Slang accepts in a single compilation unit."""
    errors = compilation_errors(compiled, sources)
    inputs, design = _split_messages(compiled, errors)
    return (*forward_references(compiled), *inputs), design


def check_warnings(compiled: CompiledInputs, moves: tuple[str, ...]) -> tuple[str, ...]:
    """Keep warnings visible even if the check also reports errors."""
    warnings = [
        item
        for item in compiled.model.getAllDiagnostics()
        if not item.isError() and item.code != Diags.DuplicateDefinition
    ]
    inputs, design = _split_messages(compiled, warnings)
    lines: list[str] = []
    if moves or inputs:
        lines.extend(("File order and input warnings", *moves, *inputs))
    if design:
        lines.extend(("Design warnings", *design))
    return tuple(lines)
