"""Validate a single-unit list and conservatively remove unused inputs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import section
from ..run_report import decisions
from ..syntax import buffer_text
from . import debug
from .compiler import (
    compilation_errors,
    compile_sources,
    format_diagnostics,
    has_inputs,
    raw_errors,
    syntax_members,
)
from .snapshot import capture_single_unit, package_change

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, SourceManager
    from pyslang.ast import Compilation

    from ....api.rtl import SourceList
    from .compiler import CompiledInputs
    from .snapshot import SingleUnitSnapshot


log = logging.getLogger("vectra.api.single_unit")


@dataclass(frozen=True)
class SingleUnitReport:
    """Compiler errors and inputs that appear unused for the requested tops."""

    diagnostics: tuple[str, ...] = ()
    unused_files: tuple[Path, ...] = ()
    unused_vlibs: tuple[Path, ...] = ()


def validate_single_unit(sources: SourceList) -> SingleUnitReport:
    """Compile the supplied files in source-list order and report unused candidates.

    Filter unknown-module diagnostics for known black boxes and modules in
    unselected File Sets. Explicit exclusions may still cause compilation errors.
    """
    with debug.operation("validate_single_unit", sources):
        if not has_inputs(sources):
            return SingleUnitReport()
        compiled = compile_sources(sources)
        errors = format_diagnostics(compiled.driver, compilation_errors(compiled, sources))
        if errors:
            return SingleUnitReport(diagnostics=errors)
        return _unused_report(sources, compiled)


# A CLI can request an unused-input report from the same verified compilation.
check_report: ContextVar[Callable[[SingleUnitReport, tuple[str, ...]], None] | None] = ContextVar(
    "check_report", default=None
)


def narrow_single_unit(sources: SourceList) -> SourceList:
    """Remove unused inputs only when the design and raw diagnostics stay the same."""
    if not has_inputs(sources):
        return sources
    with debug.operation("narrow_single_unit", sources):
        compiled = compile_sources(sources)
        return _narrow_checked(sources, compiled)


def _explicit_check(
    sources: SourceList,
    compiled: CompiledInputs,
    moves: tuple[str, ...],
    report: Callable[[SingleUnitReport, tuple[str, ...]], None],
) -> None:
    from .check import check_errors, check_warnings

    order, design = check_errors(compiled, sources)
    errors = order + design
    if trace := decisions.get():
        trace.diagnostics = errors
    summary = SingleUnitReport(diagnostics=errors) if errors else _unused_report(sources, compiled)
    report(summary, check_warnings(compiled, moves))
    if errors:
        raise SingleUnitCheckError(sources, design, order_errors=order)


def _order_warnings(original: CompiledInputs | None, compiled: CompiledInputs) -> tuple[str, ...]:
    trace = decisions.get()
    checking = check_report.get() is not None
    if original is None or not (trace or checking or log.isEnabledFor(logging.WARNING)):
        return ()
    from .check import sorting_warnings

    warnings = tuple(sorting_warnings(original, compiled, explicit_check=checking))
    if trace:
        trace.order_warnings = warnings
    return warnings


def finish_check(
    sources: SourceList, compiled: CompiledInputs, original: CompiledInputs | None, *, narrow: bool
) -> SourceList:
    """Check the final order on demand. Ordinary tool runs only warn about moves."""
    warnings = _order_warnings(original, compiled)
    if report := check_report.get():
        _explicit_check(sources, compiled, warnings, report)
        return sources
    if warnings:
        log.warning("File order warning: %s", "\n".join(warnings))
    if trace := decisions.get():
        trace.diagnostics = format_diagnostics(
            compiled.driver, compilation_errors(compiled, sources)
        )
    elif log.isEnabledFor(logging.DEBUG):
        compilation_errors(compiled, sources)
    if narrow:
        with debug.operation("narrow_single_unit", sources):
            return _narrow_checked(sources, compiled)
    return sources


def _unused_report(sources: SourceList, compiled: CompiledInputs) -> SingleUnitReport:
    if not sources.tops:
        return SingleUnitReport()
    return _unused_inputs(sources, *_unused_paths(compiled))


def _narrow_checked(sources: SourceList, compiled: CompiledInputs) -> SourceList:
    if not sources.tops:
        return sources
    # Standalone narrowing may reach here before any diagnostic request.
    # Instance counts are only meaningful after elaborating all selected roots.
    compiled.model.getAllDiagnostics()
    roots = compiled.model.getRoot().topInstances
    if not set(sources.tops).issubset(instance.name for instance in roots):
        return sources
    loaded, unused = _unused_paths(compiled)
    report = _unused_inputs(sources, loaded, unused)
    if not report.unused_files and not report.unused_vlibs:
        return sources
    reduced = _without_unused(sources, report)
    with section(
        log, "Checking reduction: files=%d vlibs=%d", len(reduced.files), len(reduced.vlibs)
    ):
        reason = _check_reduction(compiled, reduced, unused)
    if reason:
        if trace := decisions.get():
            trace.reduction_fallback = reason
        log.warning(
            "Kept the original single-unit source list because the trial %s "
            "(source files=%d, Verilog libraries=%d)",
            reason,
            len(report.unused_files),
            len(report.unused_vlibs),
        )
        return sources
    log.debug(
        "Reduction accepted: removed files=%d vlibs=%d",
        len(report.unused_files),
        len(report.unused_vlibs),
    )
    return reduced


def _without_unused(sources: SourceList, report: SingleUnitReport) -> SourceList:
    unused_files = set(report.unused_files)
    unused_vlibs = set(report.unused_vlibs)
    return replace(
        sources,
        files=tuple(path for path in sources.files if path not in unused_files),
        package_files=tuple(path for path in sources.package_files if path not in unused_files),
        vlibs=tuple(path for path in sources.vlibs if path not in unused_vlibs),
    )


def _check_reduction(
    original: CompiledInputs, reduced: SourceList, unused: set[Path]
) -> str | None:
    try:
        trial = compile_sources(reduced)
    except InvalidPackage as error:
        return f"prevented recompilation: {error}"
    if raw_errors(trial) != raw_errors(original):
        return "changed PySlang errors"
    if reason := package_change(original.model, trial.model):
        return reason
    return _input_change(capture_single_unit(original), capture_single_unit(trial), unused)


def _input_change(
    before: SingleUnitSnapshot, after: SingleUnitSnapshot, unused: set[Path]
) -> str | None:
    if (after.definitions, after.exports) != (before.definitions, before.exports):
        return "changed elaborated definitions or DPI exports"
    if after.loaded - before.loaded:
        return "loaded different source or library files"
    lost = before.loaded - after.loaded
    if uncertain := lost - unused:
        return f"dropped an input whose role could not be determined ({min(uncertain)})"
    expected = tuple(item for item in before.members if item[0] not in lost)
    if after.members != expected:
        return "changed the active preprocessed syntax"
    return None


def _module_only_files(compilation: Compilation) -> set[Path]:
    from pyslang.syntax import SyntaxKind

    modules: set[Path] = set()
    other: set[Path] = set()
    manager: SourceManager = compilation.sourceManager
    for tree in compilation.getSyntaxTrees():
        for node in syntax_members(tree):
            path = manager.getFullPath(node.sourceRange.start.buffer)
            if node.kind == SyntaxKind.ModuleDeclaration:
                modules.add(path)
            else:
                other.add(path)
    return modules - other


def _loaded_files(manager: SourceManager, buffers: list[BufferID]) -> tuple[set[Path], set[Path]]:
    from pyslang import BufferKind

    paths: set[Path] = set()
    keep: set[Path] = set()
    for buffer in buffers:
        kind = manager.getBufferKind(buffer)
        if kind not in {BufferKind.DesignFile, BufferKind.LibraryFile, BufferKind.IncludeFile}:
            continue
        path = manager.getFullPath(buffer)
        if kind != BufferKind.IncludeFile:
            paths.add(path)
        # Directives (including macros) and includes may be used outside the file's modules.
        if kind == BufferKind.IncludeFile or "`" in buffer_text(manager, buffer):
            keep.add(path)
    return paths, keep


def _unused_paths(compiled: CompiledInputs) -> tuple[set[Path], set[Path]]:
    manager: SourceManager = compiled.driver.sourceManager
    loaded, keep = _loaded_files(manager, compiled.buffers)
    keep.update(
        manager.getFullPath(definition.location.buffer)
        for definition in compiled.model.getDefinitions()
        if definition.instanceCount > 0
    )
    return loaded, _module_only_files(compiled.model) - keep


def _unused_inputs(
    sources: SourceList, loaded: set[Path], candidates: set[Path]
) -> SingleUnitReport:
    files = {path: path.resolve() for path in sources.files}
    libraries = {path: path.resolve() for path in sources.vlibs}
    # Slang may label a file found via -y as a design input. Only paths that
    # were not passed directly (as sources or -v) prove a search directory was used.
    searched = loaded - candidates - set(files.values()) - set(libraries.values())
    # Command-line defines create synthetic buffers without filesystem paths.
    used_dirs = {path.parent for path in searched if path.is_absolute()}
    # Slang resolves symlinks. An external target can hide the directory
    # that supplied a cell, so keep the search path intact in that case.
    known_dirs = used_dirs.issubset(libraries.values())
    report = SingleUnitReport(
        unused_files=tuple(path for path, resolved in files.items() if resolved in candidates),
        unused_vlibs=tuple(
            path
            for path, resolved in libraries.items()
            if resolved in candidates
            or (known_dirs and resolved.is_dir() and resolved not in used_dirs)
        ),
    )
    if log.isEnabledFor(logging.DEBUG):
        with section(log, "Library lookup: origins known=%s", known_dirs):
            debug.listing("Used directories", sorted(used_dirs))
            debug.listing("Unused file candidates", report.unused_files)
            debug.listing("Unused vlib candidates", report.unused_vlibs)
    return report
