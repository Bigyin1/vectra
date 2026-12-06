"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping

from ...api.errors import InvalidPackage
from ...api.records import ComponentKind, Record
from ...api.rtl import RtlMetadata


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def is_packaged_rtl(record: Record) -> bool:
    """Identify a technology or memory primary with models distributed as artifacts."""
    if record.component_kind not in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return False
    return record.primary_ref == record.ref
