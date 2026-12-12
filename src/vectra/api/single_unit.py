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

if TYPE_CHECKING:
    from .rtl import SourceList


def order_single_unit(
    sources: SourceList, *, packages_only: bool = False, narrow: bool = False
) -> SourceList:
    """Resolve a single-unit order from proven dependencies and authored intent.

    With ``packages_only``, sort active package providers within each component
    and check the result. Leave all other files in their relative order.

    Keep each component in its resolved position. By default, respect the order of
    literal file paths. Infer include directories where the manifest leaves
    them open. Add a required standalone header or use textual inclusion
    for a redundant one.
    With narrow=True, reuse the checked compilation to remove unused inputs.
    Raise InvalidPackage when a compilation or its order cannot be resolved.
    """
    from .._internal.rtl.single_unit.order import order_inputs, sort_packages

    if not sources.files and not sources.tops:
        return sources
    with operation("sort_packages" if packages_only else "order_single_unit", sources):
        ordered, compiled = sort_packages(sources) if packages_only else order_inputs(sources)
    if not narrow or not ordered.tops:
        return ordered
    with operation("narrow_single_unit", ordered):
        return narrow_checked(ordered, compiled.driver, compiled.model, compiled.buffers)


__all__ = ["SingleUnitReport", "narrow_single_unit", "order_single_unit", "validate_single_unit"]
