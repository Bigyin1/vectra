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
from .config import Ordering, SingleUnitOptions

if TYPE_CHECKING:
    from .rtl import SourceList


def order_single_unit(
    sources: SourceList, *, packages_only: bool = False, narrow: bool = False
) -> SourceList:
    """Resolve a single-unit order from proven dependencies and authored intent.

    With ``packages_only``, default to moving only active package providers.
    Dependencies can override the default for their own files in ``vectra.yaml``.

    Keep each component in its resolved position. By default, respect the order of
    literal file paths. Infer include directories where the manifest leaves
    them open. Add a required standalone header or use textual inclusion
    for a redundant one.
    With narrow=True, reuse the checked compilation to remove unused inputs.
    Raise InvalidPackage when a compilation or its order cannot be resolved.
    """
    ordering = Ordering.PACKAGES if packages_only else Ordering.FULL
    return _ordered_sources(sources, SingleUnitOptions(ordering=ordering, narrow=narrow))


def _ordered_sources(sources: SourceList, options: SingleUnitOptions) -> SourceList:
    from .._internal.rtl.single_unit.order import order_inputs, sort_packages

    packages_only = sources._ordering(options) is Ordering.PACKAGES

    if not sources.files and not sources.tops:
        return sources
    with operation("sort_packages" if packages_only else "order_single_unit", sources):
        prepare = sort_packages if packages_only else order_inputs
        ordered, compiled = prepare(sources, options)
    if not options.narrow or not ordered.tops:
        return ordered
    with operation("narrow_single_unit", ordered):
        return narrow_checked(ordered, compiled.driver, compiled.model, compiled.buffers)


__all__ = ["SingleUnitReport", "narrow_single_unit", "order_single_unit", "validate_single_unit"]
