"""Public API for explicit RTL validation."""

from __future__ import annotations

from .._internal.rtl.model import SourceList
from .._internal.rtl.slang.diagnostics import RtlDiagnostic, SlangReport
from .._internal.rtl.slang.options import SlangOptions
from .._internal.rtl.slang.pipeline import check_sources


def run_slang(sources: SourceList, *, options: SlangOptions | None = None) -> SlangReport:
    """Check the supplied order without changing inputs or writing a report."""
    return check_sources(sources, options=options or SlangOptions())


__all__ = ["RtlDiagnostic", "SlangOptions", "SlangReport", "run_slang"]
