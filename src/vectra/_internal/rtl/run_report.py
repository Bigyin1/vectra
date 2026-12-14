"""Record one explicit Slang invocation for CLI users."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from itertools import islice
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import uuid4

import yaml  # type: ignore[import-untyped]

from ...api.config import LogLevel
from ...api.errors import CatalogError
from ..timing import measure
from .single_unit import debug
from .single_unit.diagnostics import SlangReport

if TYPE_CHECKING:
    from pathlib import Path

    from ...api.config import VectraConfig
    from .model import SourceList
    from .single_unit.compiler import CompiledInputs


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class SlangRun:
    """CLI-only evidence for a single report."""

    compiled: CompiledInputs | None = None
    inputs: SourceList | None = None
    output: SourceList | None = None
    suppressed: dict[str, str] = field(default_factory=dict)
    started_at: str = field(default_factory=_utc_now)
    start: float = field(default_factory=perf_counter)
    timings: dict[str, float] = field(default_factory=dict)


log = logging.getLogger(__name__)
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


def _source_groups(inputs: SourceList) -> list[dict[str, object]]:
    return [
        {
            "component": str(block.component),
            "target": str(block.target),
            "fileset": block.fileset,
            "add": list(block.add),
            "files": list(map(str, block.files)),
        }
        for block in inputs._layout.groups
    ]


def _details(inputs: SourceList, trace: SlangRun, limit: int | None) -> dict[str, object]:
    data: dict[str, object] = {
        "target": inputs.target,
        "tops": list(inputs.tops),
        "incdirs": list(map(str, inputs.incdirs)),
        "vlibs": list(map(str, inputs.vlibs)),
        "target_overrides": [asdict(item) for item in inputs._layout.target_overrides],
        "auto_incdirs_overrides": dict(inputs._layout.auto_incdirs_overrides),
        "timings_ms": {name: round(ms, 3) for name, ms in trace.timings.items()},
        "context": dict(inputs.context),
        "timescale": inputs.slang.timescale,
        "tool_cwd": str(inputs.tool_cwd) if inputs.tool_cwd else None,
        "defines": list(inputs.defines),
        "input_files": list(map(str, inputs.files)),
        "encrypted_files": list(map(str, inputs.encrypted_files)),
        "encrypted_vlibs": list(map(str, inputs.encrypted_vlibs)),
        "blackbox_files": list(map(str, inputs.blackbox_files)),
        "blackbox_vlibs": list(map(str, inputs.blackbox_vlibs)),
        "source_groups": _source_groups(inputs),
    }
    output, compiled = trace.output, trace.compiled
    if output is None or compiled is None:
        return data

    before = compiled.sources if output.files != inputs.files else output
    data.update(
        statistics={
            "files": len(output.files),
            "package_files": {
                "before": len(before.package_files),
                "after": len(output.package_files),
            },
            "incdirs": len(output.incdirs),
            "vlibs": len(output.vlibs),
        },
        output_files=list(map(str, output.files)),
        package_files=list(map(str, output.package_files)),
    )
    changes = (
        {"file": str(path), "from": old, "to": new, "reason": reason}
        for path, old, new, reason in debug.moves(inputs.files, before)
    )
    for key, records in (("package_moves", changes), ("includes", debug.include_events(compiled))):
        data[key] = list(islice(records, limit))
        data[f"{key}_omitted"] = sum(1 for _ in records)
    data["suppressed_modules"] = trace.suppressed
    return data


def _diagnostic_fields(
    report: SlangReport,
    *,
    warning_limit: int | None = None,
    pyslang_warnings: bool = False,
) -> dict[str, object]:
    result: dict[str, object] = {"rollup": report.rollup}
    for group in ("order_errors", "design_errors"):
        result[group] = [i.record() for i in report.visible_issues if i.group == group]
    groups = ("order_warnings", "design_warnings") if pyslang_warnings else ("order_warnings",)
    for group in groups:
        warnings = [i for i in report.visible_issues if i.group == group]
        shown = warnings[:warning_limit]
        result[group] = [i.record() for i in shown]
        result[f"{group}_omitted"] = len(warnings) - len(shown)
    return result


@contextmanager
def slang_run() -> Iterator[SlangRun]:
    """Collect phase timings only for an explicit CLI invocation."""
    trace = SlangRun()
    token = _timings.set(trace.timings)
    try:
        yield trace
    finally:
        _timings.reset(token)


def write_report(path: Path, config: VectraConfig, trace: SlangRun, report: SlangReport) -> None:
    """Write a fresh result for successful and failed checks alike."""
    limit = None if config.log_level == LogLevel.DEBUG else config.diagnostics.max_items
    data = {
        "status": "failed" if report.failed else "passed",
        "run_id": uuid4().hex,
        "started_at": trace.started_at,
        "generated_at": _utc_now(),
        "elapsed_ms": round((perf_counter() - trace.start) * 1000, 3),
        **_diagnostic_fields(report, warning_limit=limit, pyslang_warnings=config.slang.warnings),
        "auto_incdirs": config.auto_incdirs,
        "options": {
            "single_unit": config.single_unit,
            "sort_packages": config.sort_packages,
            **config.slang.model_dump(mode="json", exclude={"report", "timescale"}),
        },
    }
    if trace.inputs is not None:
        data.update(_details(trace.inputs, trace, limit))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as stream:
            yaml.dump(
                data,
                stream,
                Dumper=getattr(yaml, "CSafeDumper", yaml.SafeDumper),
                sort_keys=False,
                allow_unicode=True,
            )
    except (OSError, yaml.YAMLError, UnicodeError) as error:
        raise CatalogError(f"Cannot write Slang report {path}: {error}") from error
    log.info("Wrote Slang report %s (run_id=%s)", path, data["run_id"])
