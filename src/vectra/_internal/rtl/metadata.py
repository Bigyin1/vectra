"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from .. import PACKAGED_SOURCES_MANIFEST
from ..packages.records import Record


def has_rtl_inputs(record: Record) -> bool:
    """Identify a package that can contribute to an RTL source list."""
    return "rtl" in record.types


def is_rtl_model_package(record: Record) -> bool:
    """Identify packages that can supply RTL models as artifacts."""
    if {"techlib", "compiled-memory"}.intersection(record.types):
        return True
    return (
        has_rtl_inputs(record)
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )


def is_macro(record: Record) -> bool:
    return bool({"hard-macro", "compiled-memory"}.intersection(record.types))
