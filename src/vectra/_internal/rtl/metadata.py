"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping

from ...api.errors import InvalidPackage
from ...api.records import ComponentKind, Record
from ...api.rtl import RtlMetadata
from .manifest import PACKAGED_SOURCES_MANIFEST


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def is_packaged_rtl(record: Record) -> bool:
    """Identify a primary whose RTL inputs come from packaged files."""
    if record.primary_ref != record.ref:
        return False
    if record.component_kind in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return True
    return (
        record.component_kind is ComponentKind.SOFT_IP
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )
