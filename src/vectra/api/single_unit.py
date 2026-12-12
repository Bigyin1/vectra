"""Public API for single-unit RTL ordering, validation, and narrowing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
    narrow_checked,
    narrow_single_unit,
    validate_single_unit,
)
from .config import SingleUnitOptions

if TYPE_CHECKING:
    from .rtl import SourceList


def sort_packages(sources: SourceList, *, narrow: bool = False) -> SourceList:
    """Move active SV packages before their users within each component.

    Check the resulting compilation unit and optionally narrow it for the selected tops.
    Keep the relative order of non-package files and the declared include directories.
    """
    return _sort_packages(sources, SingleUnitOptions(narrow=narrow))


def _sort_packages(sources: SourceList, options: SingleUnitOptions) -> SourceList:
    from .._internal.rtl.single_unit.order import sort_and_check

    if not sources.files and not sources.tops:
        return sources
    with operation("sort_packages", sources):
        ordered, compiled = sort_and_check(sources, options)
    if not options.narrow or not ordered.tops:
        return ordered
    with operation("narrow_single_unit", ordered):
        return narrow_checked(ordered, compiled.driver, compiled.model, compiled.buffers)


__all__ = ["SingleUnitReport", "narrow_single_unit", "sort_packages", "validate_single_unit"]
