"""Predicates for RTL packages and graph records. No file access is required."""

from __future__ import annotations

from vectra.api.errors import InvalidPackage
from vectra.api.package import Package
from vectra.api.records import Record

from ._internal.model import rtl_policy


def _policy(package: Package | Record) -> tuple[str, bool] | None:
    data = package.interfaces.get("vectra.rtl")
    if data is None:
        return None
    try:
        return rtl_policy(data.metadata.get("rtl_kind"), data.metadata.get("macro_boundary"))
    except InvalidPackage as error:
        raise InvalidPackage(f"{package.ref}: {error}") from error


def rtl_kind_of(package: Package | Record) -> str | None:
    """Return the producer's RTL classification, if declared."""
    policy = _policy(package)
    return policy[0] if policy else None


def has_rtl_inputs(package: Package | Record) -> bool:
    """Include source packages and packaged models, including technology libraries."""
    kind = rtl_kind_of(package)
    return kind is not None and (package.has_source or _has_models(kind, package.file_names))


def _has_models(kind: str, names: tuple[str, ...]) -> bool:
    return kind == "compiled-memory" or any(name.startswith("rtl/") for name in names)


def is_macro_package(package: Package | Record) -> bool:
    """Identify RTL traversal boundaries declared by the producing flow."""
    policy = _policy(package)
    return policy[1] if policy else False
