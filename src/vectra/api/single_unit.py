"""Public API for single-unit RTL ordering, validation, and narrowing."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .._internal.rtl.run_report import timed
from .._internal.rtl.single_unit.compiler import compile_sources, has_inputs, require_top
from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
    check_report,
    deliver_report,
    finish_check,
    narrow_single_unit,
    validate_single_unit,
)
from .config import Ordering, SingleUnitOptions
from .rtl import SourceList, SourceOrderBlock

if TYPE_CHECKING:
    from pathlib import Path

    from .records import Ref


def sort_packages(sources: SourceList, *, narrow: bool = False) -> SourceList:
    """Put active SV packages first in each File Set, in dependency order.

    A directly constructed SourceList without groups is one sortable group.
    Unrelated compiler errors do not block sorting. Narrowing preserves diagnostics.
    Keep the relative order of non-package files and retained include directories.
    """
    return _prepare_single_unit(sources, SingleUnitOptions(narrow=narrow))


def _sortable_groups(sources: SourceList) -> dict[Path, int]:
    """Map files to their File Set, skipping groups that cannot change."""
    groups = sources._order or (SourceOrderBlock(sources.files),)
    sortable = {}
    for index, group in enumerate(groups):
        if len(group.files) > 1:
            sortable.update(dict.fromkeys(group.files, index))
    return sortable


def _prepare_single_unit(
    sources: SourceList, options: SingleUnitOptions, *, root: Ref | None = None
) -> SourceList:
    if check_report.get():
        require_top(sources)
    if not has_inputs(sources):
        deliver_report(sources, SingleUnitReport())
        return sources
    if options.ordering is Ordering.PACKAGES and (groups := _sortable_groups(sources)):
        from .._internal.rtl.single_unit.packages import prepare_packages

        with operation("sort_packages", sources):
            sources, original, compiled = prepare_packages(sources, groups)
    elif options.narrow or check_report.get() or (root is not None and sources.tops):
        from .._internal.rtl.single_unit.packages import active_packages

        with operation("check_single_unit", sources), timed("initial_compile"):
            compiled = compile_sources(sources)
            original = None
            sources = active_packages(sources, compiled)
    else:
        from .._internal.rtl.syntax import package_names

        return replace(sources, package_files=tuple(p for p in sources.files if package_names(p)))
    if root is not None and sources.tops:
        compiled.validate_tops(root)
    return finish_check(sources, compiled, original, narrow=options.narrow)


__all__ = ["SingleUnitReport", "narrow_single_unit", "sort_packages", "validate_single_unit"]
