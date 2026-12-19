"""Check the exact compilation order supplied to the tool."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage

from . import debug
from .diagnostics import SlangReport
from .driver import compile_sources
from .options import SlangOptions
from .parse_limit import ParseErrorLimit
from .timing import timed

if TYPE_CHECKING:
    from ..model import SourceList
    from .timing import SlangRun


def check_sources(
    sources: SourceList, options: SlangOptions | None = None, *, trace: SlangRun | None = None
) -> SlangReport:
    from .validation import check_messages, parse_messages, top_errors

    options = options or SlangOptions()
    if not sources.tops:
        raise InvalidPackage(
            f"RTL validation requires a top for target {sources.target!r}. "
            "Pass TOP to slang or set tops for this target in sources.yaml."
        )
    if not sources._analysis_files:
        raise InvalidPackage("PySlang requires a top outside blackbox File Sets and vlibs")
    with debug.operation("slang", sources):
        try:
            with timed("initial_compile"):
                compiled = compile_sources(sources, options)
        except ParseErrorLimit as error:
            return error.report
        if trace is not None:
            trace.compiled = compiled
        with timed("diagnostics"):
            errors = top_errors(compiled)
            messages = parse_messages(compiled) if errors else check_messages(compiled)
            issues = errors + tuple(messages)
            if trace is not None and not errors and compiled.missing:
                trace.suppressed = {
                    **dict.fromkeys(sorted(compiled.blackboxed), "blackbox"),
                    **{
                        name: f"{f.component}/{f.name}"
                        for name, f in sorted(compiled.omitted.items())
                    },
                }
            return SlangReport(issues, local_only=options.local_only)
