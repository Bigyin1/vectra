"""Group diagnostics for an explicit single-unit check."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .compiler import compilation_errors, format_diagnostics
from .packages import forward_references

if TYPE_CHECKING:
    from pyslang import Diagnostic

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs


def _input_issue(item: Diagnostic) -> bool:
    from pyslang import Diags, DiagSubsystem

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
    messages = format_diagnostics(compiled.driver, inputs)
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
    from pyslang import Diags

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
