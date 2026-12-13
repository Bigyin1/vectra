"""Public API for single-unit RTL ordering, validation, and narrowing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._internal.rtl.single_unit.compiler import compile_sources
from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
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

    Unrelated compiler errors do not block sorting. Narrowing preserves diagnostics.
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
        from .._internal.rtl.single_unit.packages import prepare_packages

        with operation("sort_packages", sources):
            sources, compiled, errors = prepare_packages(sources, options)
    elif options.narrow or check_report.get():
        with operation("check_single_unit", sources):
            compiled = compile_sources(sources)
            errors = None
    else:
        return sources
    return finish_check(sources, compiled, errors, narrow=options.narrow)


__all__ = ["SingleUnitReport", "narrow_single_unit", "sort_packages", "validate_single_unit"]
