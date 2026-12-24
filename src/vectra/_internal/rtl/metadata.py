"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from ..packages.records import Record


def has_rtl_inputs(record: Record) -> bool:
    """Identify a package that can contribute to an RTL source list."""
    return "rtl" in record.pkg_types


def is_macro(record: Record) -> bool:
    return bool({"hard-macro", "compiled-memory"}.intersection(record.pkg_types))
