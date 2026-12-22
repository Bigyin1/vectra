"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record

from .model import RtlMetadata


def rtl_metadata(record: Record) -> RtlMetadata | None:
    data = record.interfaces.get("vectra.rtl")
    return read_rtl_metadata(data.metadata) if data else None


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error
