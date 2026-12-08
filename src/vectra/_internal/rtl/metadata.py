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
    fields = payload["rtl"]
    if isinstance(fields, Mapping) and "target" in fields:
        fields = dict(fields)
        fields.setdefault("release_target", fields.pop("target"))
    try:
        return RtlMetadata(**fields)
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def has_rtl_inputs(record: Record) -> bool:
    """Identify a package that can contribute to an RTL source list."""
    return (record.has_source and record.ref.team in (None, "rtl")) or is_rtl_model_package(record)


def is_rtl_model_package(record: Record) -> bool:
    """Identify primary packages that can supply RTL models as artifacts."""
    if record.primary_ref != record.ref:
        return False
    if record.component_kind in (ComponentKind.TECHLIB, ComponentKind.COMPILED_MEMORY):
        return True
    return (
        record.component_kind is ComponentKind.SOFT_IP
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )
