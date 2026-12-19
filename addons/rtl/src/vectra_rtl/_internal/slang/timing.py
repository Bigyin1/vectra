"""Collect optional timings and evidence for a Slang run."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import TYPE_CHECKING

from vectra.api.diagnostics import measure

if TYPE_CHECKING:
    from ..model import SourceList
    from .compilation import CompiledInputs


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class SlangRun:
    """CLI-only evidence for a single report."""

    compiled: CompiledInputs | None = None
    inputs: SourceList | None = None
    output: SourceList | None = None
    suppressed: dict[str, str] = field(default_factory=dict)
    started_at: str = field(default_factory=utc_now)
    start: float = field(default_factory=perf_counter)
    timings: dict[str, float] = field(default_factory=dict)


log = logging.getLogger("vectra." + __name__)
_timings: ContextVar[dict[str, float] | None] = ContextVar("rtl_timings", default=None)


_PHASES = {
    "initial_compile": "Parsing RTL with PySlang",
    "package_order": "Ordering packages",
    "recompile": "Recompiling reordered inputs",
    "diagnostics": "Analyzing RTL inputs",
}


def timed(phase: str) -> AbstractContextManager[None]:
    """Accumulate RTL report timings even for phases with no progress message."""
    timings = _timings.get()
    label = _PHASES.get(phase)
    if timings is None:
        return measure(label, log)

    def record(elapsed: float) -> None:
        timings[phase] = timings.get(phase, 0.0) + elapsed

    return measure(label, log, record=record)


@contextmanager
def slang_run() -> Iterator[SlangRun]:
    """Collect phase timings only for an explicit CLI invocation."""
    trace = SlangRun()
    token = _timings.set(trace.timings)
    try:
        yield trace
    finally:
        _timings.reset(token)
