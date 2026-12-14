"""Public API for RTL package ordering and validation."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from .._internal.rtl.run_report import SlangRun, timed
from .._internal.rtl.single_unit import debug
from .._internal.rtl.single_unit.compiler import (
    CompiledInputs,
    compile_sources,
    has_inputs,
    require_top,
)
from .._internal.rtl.single_unit.diagnostics import RtlDiagnostic, SlangReport
from .._internal.rtl.single_unit.parse_limit import ParseErrorLimit
from .rtl import SourceList, SourceOrderBlock

if TYPE_CHECKING:
    from pathlib import Path


log = logging.getLogger(__name__)


def sort_packages(sources: SourceList) -> SourceList:
    """Put active SV packages first in each File Set, in dependency order.

    A directly constructed SourceList without groups is one sortable group.
    Unrelated compiler errors do not block sorting.
    Keep the relative order of non-package files and include directories.
    """
    return _prepare_inputs(sources, sort_packages=True, check_selection=False)


def _sortable_groups(sources: SourceList) -> dict[Path, int]:
    """Map files to their File Set, skipping groups that cannot change."""
    groups = sources._order or (SourceOrderBlock(sources.files),)
    sortable = {}
    for index, group in enumerate(groups):
        if len(group.files) > 1:
            sortable.update(dict.fromkeys(group.files, index))
    for path in sources._skipped_files:
        sortable.pop(path, None)
    return sortable


def _compile(
    sources: SourceList, groups: dict[Path, int], *, announce: bool
) -> tuple[SourceList, CompiledInputs, tuple[RtlDiagnostic, ...]]:
    from .._internal.rtl.single_unit.check import sorting_warnings
    from .._internal.rtl.single_unit.packages import (
        active_packages,
        forward_references,
        prepare_packages,
    )

    if groups:
        with debug.operation("sort_packages", sources):
            sources, original, compiled = prepare_packages(sources, groups)
            early = tuple(forward_references(compiled))
            warnings = tuple(sorting_warnings(original, compiled, early))
            if warnings:
                sources = replace(sources, _order_warnings=warnings)
            if announce and (warnings or early) and log.isEnabledFor(logging.WARNING):
                log.warning(
                    "File order warning: %s",
                    "\n".join(i.rendered or i.message for i in warnings + early),
                )
    else:
        with timed("initial_compile"):
            compiled = compile_sources(sources)
            sources = active_packages(sources, compiled)
            early = () if announce else tuple(forward_references(compiled))
    if log.isEnabledFor(logging.DEBUG):
        debug.listing("Active package files", sources.package_files)
    return sources, compiled, early


def _prepare_inputs(
    sources: SourceList, *, sort_packages: bool, check_selection: bool = True
) -> SourceList:
    if not has_inputs(sources):
        return sources
    groups = _sortable_groups(sources) if sort_packages else {}
    if not groups and not (check_selection and sources._has_selected_tops):
        from .._internal.rtl.syntax import package_names

        return replace(
            sources, package_files=tuple(p for p in sources._analysis_files if package_names(p))
        )
    try:
        ordered, compiled, _ = _compile(sources, groups, announce=True)
    except ParseErrorLimit as error:
        log.warning("Keeping original inputs without package sorting or top validation.\n%s", error)
        return sources
    if check_selection:
        from .._internal.rtl.single_unit.check import require_tops

        require_tops(ordered, compiled, strict=False)
    return ordered


def run_slang(sources: SourceList, *, sort_packages: bool = False) -> SlangReport:
    """Check a prepared list in its supplied order, without writing files.

    For raw inputs, request package ordering to reuse the final parse for validation.
    Missing or invalid tops raise InvalidPackage. Design errors are returned as issues.
    """
    return _run_slang(sources, sort_packages=sort_packages)


def _run_slang(
    sources: SourceList, *, sort_packages: bool, trace: SlangRun | None = None
) -> SlangReport:
    from .._internal.rtl.single_unit.check import check_messages, require_tops

    require_top(sources)
    has_inputs(sources)
    groups = _sortable_groups(sources) if sort_packages else {}
    with debug.operation("run_slang", sources):
        try:
            ordered, compiled, early = _compile(sources, groups, announce=False)
        except ParseErrorLimit as error:
            return SlangReport(error.issues)
        if trace is not None:
            trace.output = ordered
            trace.compiled = compiled
        with timed("diagnostics"):
            require_tops(ordered, compiled, strict=True)
            issues = early + ordered._order_warnings + tuple(check_messages(compiled))
            if trace is not None and compiled.missing:
                trace.suppressed = {
                    **dict.fromkeys(sorted(compiled.blackboxed), "blackbox"),
                    **{
                        name: f"{f.component}/{f.name}"
                        for name, f in sorted(compiled.omitted.items())
                    },
                }
            return SlangReport(issues)


__all__ = ["RtlDiagnostic", "SlangReport", "run_slang", "sort_packages"]
