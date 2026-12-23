"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from ...api.records import ComponentKind, Record
from .sources.paths import PACKAGED_SOURCES_MANIFEST


def has_rtl_inputs(record: Record) -> bool:
    """Identify a package that can contribute to an RTL source list."""
    return record.component_kind is not None


def is_rtl_model_package(record: Record) -> bool:
    """Identify packages that can supply RTL models as artifacts."""
    if record.component_kind in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return True
    return (
        record.component_kind is ComponentKind.SOFT_IP
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )


def is_macro(record: Record) -> bool:
    kind = record.component_kind
    return kind is not None and kind.is_macro
