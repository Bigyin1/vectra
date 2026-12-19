"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping

from ...api.errors import InvalidPackage
from ...api.records import ComponentKind, Record
from .model import RtlMetadata
from .sources.paths import PACKAGED_SOURCES_MANIFEST


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def has_rtl_inputs(record: Record) -> bool:
    """Identify a package that can contribute to an RTL source list."""
    return (
        record.is_primary and record.component_kind is not None and record.has_source
    ) or is_rtl_model_package(record)


def is_rtl_model_package(record: Record) -> bool:
    """Identify primary packages that can supply RTL models as artifacts."""
    if record.primary_ref != record.ref:
        return False
    if record.component_kind in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return True
    return (
        record.component_kind in (ComponentKind.SOFT_IP, ComponentKind.HARD_MACRO)
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )


def is_macro_primary(record: Record) -> bool:
    kind = record.component_kind
    return kind is not None and kind.is_macro and record.primary_ref == record.ref
