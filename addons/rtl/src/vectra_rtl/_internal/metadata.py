"""Validate the RTL metadata stored in a published component."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage
from vectra.api.records import Record

from .model import MACRO_KINDS, RtlMetadata
from .sources.paths import PACKAGED_SOURCES_MANIFEST

if TYPE_CHECKING:
    from vectra.api.catalog import Graph


def check_rtl_schema(graph: Graph, record: Record) -> None:
    """Use the selected producer's reader, including flow-specific RTL formats."""

    from ..packages import RtlPackage
    from ..recipes import RtlModelsRecipe

    recipe = graph.loaded_recipe(record.ref)
    if isinstance(recipe, RtlModelsRecipe):
        recipe._model_package().check_schema(record)
    elif rtl_kind_of(record) is not None:
        RtlPackage.check_schema(record)


def rtl_kind_of(record: Record) -> str | None:
    from .model import rtl_kind

    if (
        not record.is_primary
        or not isinstance(record.payload, Mapping)
        or "rtl_kind" not in record.payload
    ):
        return None
    return rtl_kind(record.payload["rtl_kind"])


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
        record.is_primary and rtl_kind_of(record) is not None and record.has_source
    ) or is_rtl_model_package(record)


def is_rtl_model_package(record: Record) -> bool:
    """Identify primary packages that can supply RTL models as artifacts."""
    if record.primary_ref != record.ref:
        return False
    kind = rtl_kind_of(record)
    if kind == "models":
        return any(name.startswith("rtl/") for name in record.file_names)
    if kind == "compiled-memory":
        return True
    return (
        kind in ("soft-ip", "hard-macro")
        and (record.is_editable or not record.has_source)
        and PACKAGED_SOURCES_MANIFEST in record.file_names
    )


def is_macro_primary(record: Record) -> bool:
    return record.is_primary and rtl_kind_of(record) in MACRO_KINDS
