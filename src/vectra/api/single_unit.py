"""Public API for single-unit RTL ordering, validation, and narrowing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._internal.rtl.single_unit.debug import operation
from .._internal.rtl.single_unit.reduction import (
    SingleUnitReport,
    narrow_single_unit,
    validate_single_unit,
)
from .errors import InvalidPackage

if TYPE_CHECKING:
    from .rtl import SourceList


def order_single_unit(sources: SourceList, *, packages_only: bool = False) -> SourceList:
    """Resolve a single-unit order from proven dependencies and authored intent.

    With ``packages_only``, sort active package providers within each component
    and check the result. Leave all other files in their relative order.

    By default, preserve the resolved dependency prefix and the relative order of
    literal file paths. Infer include directories where the manifest leaves
    them open. Add a required standalone header or use textual inclusion
    for a redundant one.
    Raise InvalidPackage when a compilation or its order cannot be resolved.
    """
    try:
        from .._internal.rtl.single_unit.order import order_inputs, sort_packages
    except ModuleNotFoundError as error:
        if error.name != "networkx":
            raise
        raise InvalidPackage(
            "Single-unit ordering requires NetworkX. Install with pip install 'vectra[slang]'."
        ) from error

    if packages_only:
        with operation("sort_packages", sources):
            return sort_packages(sources)
    with operation("order_single_unit", sources):
        return order_inputs(sources)


__all__ = ["SingleUnitReport", "narrow_single_unit", "order_single_unit", "validate_single_unit"]
