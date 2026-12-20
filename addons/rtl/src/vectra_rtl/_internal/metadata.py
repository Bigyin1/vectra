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

    from vectra.api.package import Package

    from ..packages import RtlPackage
    from ..recipes import RtlModelsRecipe

    recipe = graph.loaded_recipe(record.ref)
    if isinstance(recipe, RtlModelsRecipe) and recipe.result is not Package:
        recipe.result.check_schema(record)
    elif rtl_kind_of(record) is not None:
        RtlPackage.check_schema(record)


def rtl_kind_of(record: Record) -> str | None:
    from .model import rtl_kind

    if not isinstance(record.payload, Mapping) or "rtl_kind" not in record.payload:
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
    return (rtl_kind_of(record) is not None and record.has_source) or is_rtl_model_package(record)


def is_rtl_model_package(record: Record) -> bool:
    """Identify packages that can supply RTL models as artifacts."""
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


def is_macro_package(record: Record) -> bool:
    return rtl_kind_of(record) in MACRO_KINDS
