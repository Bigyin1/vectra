"""Predicates for RTL packages and graph records. No file access is required."""

from __future__ import annotations

from collections.abc import Mapping

from vectra.api.package import Package
from vectra.api.records import Record

from ._internal.model import MACRO_KINDS, rtl_kind
from ._internal.sources.paths import PACKAGED_SOURCES_MANIFEST


def rtl_kind_of(package: Package | Record) -> str | None:
    """Return the producer's RTL classification, if declared."""
    data = package.interfaces.get("vectra.rtl")
    payload = data.metadata if data else None
    if not isinstance(payload, Mapping) or "rtl_kind" not in payload:
        return None
    return rtl_kind(payload["rtl_kind"])


def has_rtl_inputs(package: Package | Record) -> bool:
    """Include source packages and packaged models, including technology libraries."""
    kind = rtl_kind_of(package)
    return kind is not None and (package.has_source or _has_models(kind, package.file_names))


def _has_models(kind: str, names: tuple[str, ...]) -> bool:
    if kind == "models":
        return any(name.startswith("rtl/") for name in names)
    if kind == "compiled-memory":
        return True
    return kind in ("soft-ip", "hard-macro") and PACKAGED_SOURCES_MANIFEST in names


def is_macro_package(package: Package | Record) -> bool:
    """Match hard macros and compiled memories."""
    return rtl_kind_of(package) in MACRO_KINDS
