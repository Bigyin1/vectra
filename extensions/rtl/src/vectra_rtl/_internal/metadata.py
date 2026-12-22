"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping

from vectra.api.errors import InvalidPackage

from .model import RtlMetadata


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error
