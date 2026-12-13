"""Public API for single-unit RTL ordering, validation, and narrowing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
    check_in_order,
    check_report,
    finish_check,
    narrow_single_unit,
    validate_single_unit,
)
from .config import Ordering, SingleUnitOptions

if TYPE_CHECKING:
    from .rtl import SourceList


def sort_packages(sources: SourceList, *, narrow: bool = False) -> SourceList:
    """Move active SV packages before their users within each component.

    Check the resulting compilation unit and optionally narrow it for the selected tops.
    Keep the relative order of non-package files and the declared include directories.
    """
    return _prepare_single_unit(sources, SingleUnitOptions(narrow=narrow))


def _prepare_single_unit(sources: SourceList, options: SingleUnitOptions) -> SourceList:
    if not sources.files and not sources.tops:
        if report := check_report.get():
            report(SingleUnitReport())
        return sources
    if options.ordering is Ordering.PACKAGES or any(
        block.ordering is Ordering.PACKAGES for block in sources._order
    ):
        from .._internal.rtl.single_unit.packages import sort_and_check

        with operation("sort_packages", sources):
            sources, compiled = sort_and_check(sources, options)
    else:
        compiled = check_in_order(sources)
    return finish_check(sources, compiled, narrow=options.narrow)


__all__ = ["SingleUnitReport", "narrow_single_unit", "sort_packages", "validate_single_unit"]
