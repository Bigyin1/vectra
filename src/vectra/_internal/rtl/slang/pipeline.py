"""Run one explicit PySlang check."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ..model import SourceList
from . import debug
from .diagnostics import SlangReport
from .driver import compile_sources
from .parse_limit import ParseErrorLimit
from .timing import SlangRun, timed

if TYPE_CHECKING:
    from .options import SlangOptions


def _require_top(sources: SourceList) -> None:
    """Prevent Slang from selecting all uninstantiated modules as implicit roots."""
    if not sources.tops:
        raise InvalidPackage(
            f"RTL validation requires a top for target {sources.target!r}. "
            "Pass TOP to slang or set tops for this target in sources.yaml."
        )

    if not sources._ordinary_files:
        if sources.blackbox_files:
            raise InvalidPackage("PySlang requires a top outside blackbox File Sets")
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. A top requires HDL sources in add. "
            "Use vlibs only for instance lookup."
        )


def check_sources(
    sources: SourceList, *, options: SlangOptions, trace: SlangRun | None = None
) -> SlangReport:
    try:
        from .packages import forward_references
        from .validation import check_messages
    except ImportError as error:
        raise InvalidPackage("Install vectra[slang] to use the slang command") from error

    _require_top(sources)
    with debug.operation("run_slang", sources):
        try:
            with timed("initial_compile"):
                compiled = compile_sources(sources, options)
        except ParseErrorLimit as error:
            return error.report
        if trace is not None:
            trace.output = sources
            trace.compiled = compiled
        with timed("diagnostics"):
            issues = tuple(forward_references(compiled)) + tuple(check_messages(compiled))
            if trace is not None and compiled.missing:
                trace.suppressed = {
                    **dict.fromkeys(sorted(compiled.blackboxed), "blackbox"),
                    **{
                        name: f"{f.component}/{f.name}"
                        for name, f in sorted(compiled.omitted.items())
                    },
                }
            return SlangReport(issues, local_only=options.local_only)
