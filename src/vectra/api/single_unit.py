"""Public API for RTL ordering, validation, and narrowing."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .._internal.rtl.run_report import timed
from .._internal.rtl.single_unit.compiler import compile_sources, has_inputs, require_top
from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.diagnostics import RtlDiagnostic
from .._internal.rtl.single_unit.parse_limit import ParseErrorLimit
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
    check_report,
    deliver_report,
    finish_check,
    keep_unchecked_inputs,
    narrow_single_unit,
    validate_single_unit,
)
from .config import Ordering
from .rtl import SourceList, SourceOrderBlock

if TYPE_CHECKING:
    from pathlib import Path


def sort_packages(sources: SourceList, *, narrow: bool = False) -> SourceList:
    """Put active SV packages first in each File Set, in dependency order.

    A directly constructed SourceList without groups is one sortable group.
    Unrelated compiler errors do not block sorting. Narrowing preserves diagnostics.
    Keep the relative order of non-package files and retained include directories.
    """
    return _prepare_inputs(
        sources, ordering=Ordering.PACKAGES, narrow=narrow, check_selection=False
    )


def _sortable_groups(sources: SourceList) -> dict[Path, int]:
    """Map files to their File Set, skipping groups that cannot change."""
    groups = sources._order or (SourceOrderBlock(sources.files),)
    sortable = {}
    for index, group in enumerate(groups):
        if len(group.files) > 1:
            sortable.update(dict.fromkeys(group.files, index))
    for path in sources.encrypted_files:
        sortable.pop(path, None)
    return sortable


def _prepare_inputs(
    sources: SourceList, *, ordering: Ordering, narrow: bool, check_selection: bool = True
) -> SourceList:
    try:
        return _prepare(sources, ordering=ordering, narrow=narrow, check_selection=check_selection)
    except ParseErrorLimit as error:
        return keep_unchecked_inputs(sources, error)


def _prepare(
    sources: SourceList, *, ordering: Ordering, narrow: bool, check_selection: bool
) -> SourceList:
    if check_report.get():
        require_top(sources)
    if not has_inputs(sources):
        deliver_report(sources, SingleUnitReport())
        return sources
    if ordering is Ordering.PACKAGES and (groups := _sortable_groups(sources)):
        from .._internal.rtl.single_unit.packages import prepare_packages

        with operation("sort_packages", sources):
            sources, original, compiled = prepare_packages(sources, groups)
    elif narrow or check_report.get() or (check_selection and sources._has_selected_tops):
        from .._internal.rtl.single_unit.packages import active_packages

        with operation("check_single_unit", sources), timed("initial_compile"):
            compiled = compile_sources(sources)
            original = None
            sources = active_packages(sources, compiled)
    else:
        from .._internal.rtl.syntax import package_names

        return replace(
            sources, package_files=tuple(p for p in sources._analysis_files if package_names(p))
        )
    return finish_check(sources, compiled, original, narrow=narrow, check_selection=check_selection)


__all__ = [
    "RtlDiagnostic",
    "SingleUnitReport",
    "narrow_single_unit",
    "sort_packages",
    "validate_single_unit",
]
