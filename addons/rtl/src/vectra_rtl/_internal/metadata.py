"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record

from ..filters import _has_models, rtl_kind_of
from .model import RtlMetadata

if TYPE_CHECKING:
    from vectra.api.catalog import Graph


def check_rtl_schema(graph: Graph, record: Record) -> None:
    """Check the selected reader. Other formats can also expose an RTL manifest."""
    from vectra.api.package import Package

    from ..packages import RtlPackage

    reader = graph.reader(record.ref)
    if reader is not Package:
        reader.check_schema(record)
    elif rtl_kind_of(record) is not None and record.schema_id in (None, RtlPackage.schema_id):
        RtlPackage.check_schema(record)


def read_rtl_metadata(payload: object) -> RtlMetadata | None:
    if not isinstance(payload, Mapping) or "rtl" not in payload:
        return None
    try:
        return RtlMetadata(**payload["rtl"])
    except TypeError as error:
        raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error


def is_rtl_model_package(record: Record) -> bool:
    """Choose packaged models when a source checkout is also available."""
    kind = rtl_kind_of(record)
    if kind in ("soft-ip", "hard-macro") and record.has_source and not record.is_editable:
        return False
    return kind is not None and _has_models(kind, record.file_names)
