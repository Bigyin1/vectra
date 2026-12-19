"""Public API for RTL package ordering and validation."""

from __future__ import annotations

from vectra_rtl._internal.model import SourceList
from vectra_rtl._internal.slang.diagnostics import RtlDiagnostic, SlangReport
from vectra_rtl._internal.slang.pipeline import check_sources, prepare_inputs


def sort_packages(sources: SourceList) -> SourceList:
    """Put active SV packages first in each File Set, in dependency order.

    A directly constructed SourceList without groups is one sortable group.
    Unrelated compiler errors do not block sorting.
    Keep the relative order of non-package files and include directories.
    """
    if sources._layout.top_scopes and all(
        len(group.files) <= 1 for group in sources._layout.groups
    ):
        # A prepared list with singleton File Sets already has its active packages and tops.
        return sources
    return prepare_inputs(sources, sort_packages=True)


def run_slang(sources: SourceList, *, sort_packages: bool = False) -> SlangReport:
    """Check a prepared list in its supplied order, without writing files.

    For raw inputs, request package ordering to reuse the final parse for validation.
    Missing or invalid tops raise InvalidPackage. Design errors are returned as issues.
    """
    return check_sources(sources, sort_packages=sort_packages)


__all__ = ["RtlDiagnostic", "SlangReport", "run_slang", "sort_packages"]
