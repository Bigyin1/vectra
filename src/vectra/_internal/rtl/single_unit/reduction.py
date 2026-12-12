"""Validate a single-unit list and conservatively remove unused inputs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import section
from ..run_report import decisions
from ..syntax import buffer_text
from . import debug
from .compiler import (
    check_compilation,
    compilation_errors,
    compile_sources,
    raw_errors,
    syntax_members,
)
from .snapshot import capture_single_unit, package_change

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, SourceManager
    from pyslang.ast import Compilation
    from pyslang.driver import Driver

    from ....api.rtl import SourceList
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
        if not sources.files and not sources.tops:
            return SingleUnitReport()
        driver, compilation = compile_sources(sources)
        errors = compilation_errors(driver, compilation, sources)
        if errors or not sources.tops:
            return SingleUnitReport(diagnostics=errors)
        return _unused_inputs(
            sources, *_unused_paths(driver, compilation, driver.sourceManager.getAllBuffers())
        )


def _checked_compilation(sources: SourceList) -> tuple[Driver, Compilation]:
    driver, compilation = compile_sources(sources)
    check_compilation(driver, compilation, sources)
    return driver, compilation


# The explicit CLI check also inspects unused inputs in this same compilation.
check_report: ContextVar[Callable[[SourceList], None] | None] = ContextVar(
    "check_report", default=None
)


def check_single_unit(sources: SourceList) -> None:
    """Use a detailed check when requested, otherwise skip removal analysis."""
    if report := check_report.get():
        report(sources)
        return
    if not sources.files and not sources.tops:
        return
    with debug.operation("check_single_unit", sources):
        _checked_compilation(sources)


def narrow_single_unit(sources: SourceList) -> SourceList:
    """Remove unused module files and libraries for the selected tops and defines.

    Recompile one batch of suspected unused inputs. If the trial changes the
    active design, log a warning and return the original list. Raise
    InvalidPackage if the original list fails validation.
    """
    if not sources.tops:
        check_single_unit(sources)
        return sources
    with debug.operation("narrow_single_unit", sources):
        driver, compilation = _checked_compilation(sources)
        return narrow_checked(sources, driver, compilation, driver.sourceManager.getAllBuffers())


def narrow_checked(
    sources: SourceList, driver: Driver, compilation: Compilation, buffers: list[BufferID]
) -> SourceList:
    """Narrow one verified pass, ignoring buffers retained from older order trials."""
    loaded, unused = _unused_paths(driver, compilation, buffers)
    report = _unused_inputs(sources, loaded, unused)
    if not (report.unused_files or report.unused_vlibs):
        return sources

    reduced = _without_unused(sources, report)
    with section(
        log, "Checking reduction: files=%d vlibs=%d", len(reduced.files), len(reduced.vlibs)
    ):
        reason = _check_reduction(driver, compilation, reduced, unused, buffers=buffers)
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
    driver: Driver,
    compilation: Compilation,
    reduced: SourceList,
    unused: set[Path],
    *,
    buffers: list[BufferID],
) -> str | None:
    try:
        trial_driver, trial_compilation = compile_sources(reduced)
    except InvalidPackage as error:
        return f"prevented recompilation: {error}"
    if raw_errors(trial_driver, trial_compilation) != raw_errors(driver, compilation):
        return "changed PySlang errors"
    if reason := package_change(compilation, trial_compilation):
        return reason
    before = capture_single_unit(driver, compilation, buffers=buffers)
    after = capture_single_unit(trial_driver, trial_compilation)
    return _input_change(before, after, unused)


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


def _unused_paths(
    driver: Driver, compilation: Compilation, buffers: list[BufferID]
) -> tuple[set[Path], set[Path]]:
    manager: SourceManager = driver.sourceManager
    loaded, keep = _loaded_files(manager, buffers)
    keep.update(
        manager.getFullPath(definition.location.buffer)
        for definition in compilation.getDefinitions()
        if definition.instanceCount > 0
    )
    return loaded, _module_only_files(compilation) - keep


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
