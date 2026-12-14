"""Optional YAML snapshots of RTL inputs and the decisions made while preparing them."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import TYPE_CHECKING
from urllib.parse import quote
from uuid import uuid4

import yaml  # type: ignore[import-untyped]

from ...api.config import LogLevel
from ...api.errors import CatalogError, SingleUnitCheckError
from ..timing import measure
from .report import source_list_yaml, target_overrides
from .single_unit.diagnostics import RtlDiagnostic

if TYPE_CHECKING:
    from pathlib import Path

    from ...api.config import ReportOptions, VectraConfig
    from ...api.rtl import SourceList
    from ..dependency_graph import Graph
    from .single_unit.reduction import SingleUnitReport


@dataclass
class Decisions:
    report: SingleUnitReport | None = None
    checked: bool = False
    trimmed_models: bool = False
    timings: dict[str, float] = field(default_factory=dict)
    packages_before: int | None = None
    package_moves: list[dict[str, object]] = field(default_factory=list)
    includes: list[dict[str, object]] = field(default_factory=list)
    incdir_usage: dict[str, str] = field(default_factory=dict)
    suppressed: dict[str, str] = field(default_factory=dict)
    reduction_fallback: str | None = None
    attempts: list[dict[str, object]] = field(default_factory=list)
    error_diffs: list[dict[str, object]] = field(default_factory=list)

    def narrowing(self) -> dict[str, object]:
        status = "skipped"
        if self.attempts:
            status = "accepted" if any(a["accepted"] for a in self.attempts) else "rolled_back"
        elif "narrowing" in self.timings and self.report and not self.report.unused_skipped_reason:
            status = "unchanged"
        result: dict[str, object] = {"status": status, "attempts": self.attempts}
        if self.trimmed_models:
            result.update(status="accepted", trimmed_models=True)
        if result["status"] == "accepted":
            result["partial"] = bool(self.attempts and not self.attempts[0]["accepted"])
        return result

    def record_incdirs(
        self, directories: dict[Path, Path], roots: set[Path | None], omitted: set[Path | None]
    ) -> None:
        searched = {
            event["directory"]
            for event in self.includes
            if event.get("status") == "loaded" and event.get("local") is False
        }
        for path, directory in directories.items():
            if str(directory) in searched:
                reason = "include"
            elif directory in omitted:
                reason = "omission_check"
            elif directory in roots:
                reason = "local_or_skipped"
            elif None in roots:
                reason = "uncertain_origin"
            else:
                reason = "unused"
            self.incdir_usage[str(path)] = reason


log = logging.getLogger(__name__)
decisions: ContextVar[Decisions | None] = ContextVar("rtl_decisions", default=None)


_PHASES = {
    "initial_compile": "Parsing RTL with PySlang",
    "package_order": "Ordering packages",
    "recompile": "Recompiling reordered inputs",
    "diagnostics": "Analyzing RTL inputs",
    "narrowing": "Narrowing RTL inputs",
}


def timed(phase: str) -> AbstractContextManager[None]:
    """Accumulate RTL report timings even for phases with no progress message."""
    trace = decisions.get()
    label = _PHASES.get(phase)
    if trace is None:
        return measure(label, log)

    def record(elapsed: float) -> None:
        trace.timings[phase] = trace.timings.get(phase, 0.0) + elapsed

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
        for block in inputs._order
    ]


def _counts(before: int, after: int) -> dict[str, int | float]:
    return {
        "before": before,
        "after": after,
        "reduction_pct": round(100 * (before - after) / before, 2) if before else 0.0,
    }


def _statistics(inputs: SourceList, output: SourceList, trace: Decisions) -> dict[str, object]:
    packages = len(output.package_files)
    before = trace.packages_before if trace.packages_before is not None else packages
    return {
        "files": _counts(len(inputs.files), len(output.files)),
        "package_files": {"before": before, "after": packages},
        "incdirs": _counts(len(inputs.incdirs), len(output.incdirs)),
        "vlibs": _counts(len(inputs.vlibs), len(output.vlibs)),
    }


def _tree(graph: Graph) -> dict[str, object]:
    packages = {}
    pending = [graph.root_ref]
    while pending:
        ref = pending.pop()
        if str(ref) in packages:
            continue
        children = graph.dependencies(ref)
        packages[str(ref)] = {
            "options": graph.options(ref),
            "dependencies": [str(child.ref) for child in children],
        }
        pending.extend(child.ref for child in reversed(children))
    return {"root": str(graph.root_ref), "packages": packages}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ReportWriteError(CatalogError):
    """RTL preparation succeeded but a requested report could not be saved."""


@dataclass
class ReportBatch:
    """Identify snapshots from the same resolution, including all testbenches."""

    run_id: str = field(default_factory=lambda: uuid4().hex)
    started_at: str = field(default_factory=_utc_now)
    failures: list[str] = field(default_factory=list)

    def write(self, path: Path, data: dict[str, object] | SourceList) -> None:
        # Keep collecting diagnostics and sibling reports even if one destination fails.
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._write(path, data)
        except (OSError, yaml.YAMLError, UnicodeError) as error:
            message = f"Cannot write RTL report {path} (run_id={self.run_id}): {error}"
            self.failures.append(message)
            log.error(message)

    def _write(self, path: Path, data: dict[str, object] | SourceList) -> None:
        start = perf_counter()
        header: dict[str, object] = {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "generated_at": _utc_now(),
        }
        inputs = ""
        if isinstance(data, dict):
            header.update(data)
        else:
            inputs = source_list_yaml(data)
        with path.open("w", encoding="utf-8") as stream:
            yaml.safe_dump(header, stream, sort_keys=False, allow_unicode=True)
            stream.write(inputs)
        log.info(
            "Wrote RTL report %s (run_id=%s, %.1f ms)",
            path,
            self.run_id,
            (perf_counter() - start) * 1000,
        )


def _difference(paths: tuple[Path, ...], others: tuple[Path, ...]) -> list[str]:
    exclude = set(others)
    return [str(path) for path in paths if path not in exclude]


@dataclass
class _Run:
    inputs: SourceList
    output: SourceList | None = None
    errors: tuple[str, ...] = ()
    elapsed_ms: float = 0.0

    def summary(self, trace: Decisions, limit: int | None) -> dict[str, object]:
        data: dict[str, object] = {
            "elapsed_ms": self.elapsed_ms,
            "timings_ms": {name: round(ms, 3) for name, ms in trace.timings.items()},
            "context": dict(self.inputs.context),
            "timescale": self.inputs.timescale,
            "tool_cwd": str(self.inputs.tool_cwd) if self.inputs.tool_cwd else None,
            "defines": list(self.inputs.defines),
            "input_files": list(map(str, self.inputs.files)),
            "encrypted_files": list(map(str, self.inputs.encrypted_files)),
            "encrypted_vlibs": list(map(str, self.inputs.encrypted_vlibs)),
            "blackbox_files": list(map(str, self.inputs.blackbox_files)),
            "blackbox_vlibs": list(map(str, self.inputs.blackbox_vlibs)),
            "source_groups": _source_groups(self.inputs),
            "package_moves": trace.package_moves[:limit],
            "package_moves_omitted": _omitted_count(len(trace.package_moves), limit),
            "includes": trace.includes[:limit],
            "includes_omitted": _omitted_count(len(trace.includes), limit),
            "incdir_usage": trace.incdir_usage
            or dict.fromkeys(map(str, self.inputs.incdirs), "not_analyzed"),
            "suppressed_modules": trace.suppressed,
            "narrowing": trace.narrowing(),
            "reduction_error_diffs": trace.error_diffs,
            "reduction_fallback": trace.reduction_fallback,
        }
        if self.output is not None:
            data.update(
                statistics=_statistics(self.inputs, self.output, trace),
                output_files=list(map(str, self.output.files)),
                package_files=list(map(str, self.output.package_files)),
                package_detection="pyslang" if "initial_compile" in trace.timings else "literal",
                removed_files=_difference(self.inputs.files, self.output.files),
                removed_vlibs=_difference(self.inputs.vlibs, self.output.vlibs),
                removed_incdirs=_difference(self.inputs.incdirs, self.output.incdirs),
            )
        return data


def _omitted_count(total: int, limit: int | None) -> int:
    return 0 if limit is None else max(0, total - limit)


def _diagnostic_fields(
    report: SingleUnitReport | None,
    errors: tuple[str, ...] = (),
    *,
    warning_limit: int | None = None,
    pyslang_warnings: bool = False,
) -> dict[str, object]:
    from .single_unit.reduction import SingleUnitReport

    if report is None or (errors and not report.diagnostics):
        report = SingleUnitReport(
            issues=tuple(RtlDiagnostic("order_errors", "InputError", msg) for msg in errors),
            unused_skipped_reason="input_error" if errors else "no_top",
        )
    reason = report.unused_skipped_reason
    result: dict[str, object] = {
        "rollup": report.rollup,
        "unused_analysis": {"status": "skipped" if reason else "completed", "reason": reason},
    }
    for group in ("order_errors", "design_errors"):
        result[group] = [i.record() for i in report.issues if i.group == group]
    groups = ("order_warnings", "design_warnings") if pyslang_warnings else ("order_warnings",)
    for group in groups:
        warnings = [i for i in report.issues if i.group == group]
        result[group] = [i.record() for i in warnings[:warning_limit]]
        result[f"{group}_omitted"] = _omitted_count(len(warnings), warning_limit)
    if not reason:
        result.update(
            unused_files=list(map(str, report.unused_files)),
            unused_vlibs=list(map(str, report.unused_vlibs)),
            unused_incdirs=list(map(str, report.unused_incdirs)),
        )
    return result


@contextmanager
def report_resolution_errors(config: VectraConfig) -> Iterator[ReportBatch | None]:
    """Replace stale reports if graph or manifest resolution fails before preparation."""
    reports = config.reports
    if not reports.enabled:
        yield None
        return
    batch = ReportBatch()
    try:
        yield batch
    except Exception as error:
        for filename in _filenames(reports):
            details = (
                _diagnostic_fields(None, (str(error),))
                if filename == "single-unit.yaml"
                else {"diagnostics": [str(error)]}
            )
            batch.write(reports.directory.expanduser() / filename, {"status": "failed", **details})
        raise


def _filenames(reports: ReportOptions) -> Iterator[str]:
    if reports.single_unit:
        yield "single-unit.yaml"
    if reports.compile_inputs:
        yield "compile-inputs.yaml"
    if reports.dependency_tree:
        yield "dependency-tree.yaml"


def _directory(reports: ReportOptions, bench: str | None) -> Path:
    directory = reports.directory.expanduser()
    if bench is not None:
        directory /= "tb-" + quote(bench, safe="")
    return directory


def mark_skipped(
    batch: ReportBatch, reports: ReportOptions, remaining: tuple[str, ...], failed: str
) -> None:
    """Replace results from older runs for benches omitted after a failure."""
    for name in remaining:
        marker: dict[str, object] = {
            "status": "skipped",
            "tops": [name],
            "reason": "previous_failure",
            "failed_top": failed,
        }
        for filename in _filenames(reports):
            batch.write(_directory(reports, name) / filename, marker)


@contextmanager
def report_run(
    config: VectraConfig, graph: Graph, inputs: SourceList, batch: ReportBatch, *, bench: str | None
) -> Iterator[_Run]:
    reports = config.reports
    directory = _directory(reports, bench)
    if reports.dependency_tree:
        batch.write(
            directory / "dependency-tree.yaml", {**_tree(graph), **target_overrides(inputs)}
        )
    run = _Run(inputs)
    trace = Decisions() if reports.single_unit else None
    try:
        with _capture(run, trace):
            yield run
    finally:
        if trace is not None:
            status = "passed" if trace.checked else "prepared"
            limit = None if config.log_level == LogLevel.DEBUG else config.diagnostics.max_items
            batch.write(
                directory / "single-unit.yaml",
                {
                    "status": "failed" if run.errors else status,
                    **_diagnostic_fields(
                        trace.report,
                        run.errors,
                        warning_limit=limit,
                        pyslang_warnings=inputs.pyslang_warnings,
                    ),
                    "target": inputs.target,
                    **target_overrides(inputs),
                    "tops": list(inputs.tops),
                    "auto_incdirs": config.auto_incdirs,
                    "auto_incdirs_overrides": dict(inputs._auto_incdirs_overrides),
                    "options": {
                        "single_unit": inputs.single_unit,
                        "pyslang_warnings": inputs.pyslang_warnings,
                        "ordering": config.ordering.value,
                        "narrow": config.narrow,
                    },
                    **run.summary(trace, limit),
                },
            )
        if reports.compile_inputs:
            path = directory / "compile-inputs.yaml"
            if run.output is None:
                batch.write(path, {"status": "failed", "diagnostics": list(run.errors)})
            else:
                batch.write(path, run.output)
    # Only raise an I/O failure when there is no primary exception to preserve.
    if batch.failures:
        raise ReportWriteError("\n".join(batch.failures))


@contextmanager
def _capture(run: _Run, trace: Decisions | None) -> Iterator[None]:
    token = decisions.set(trace)
    started = perf_counter()
    try:
        yield
    except SingleUnitCheckError as error:
        run.output = error.sources
        run.errors = error.diagnostics
        raise
    except Exception as error:
        run.errors = (
            trace.report.diagnostics
            if trace and trace.report and trace.report.diagnostics
            else (str(error),)
        )
        raise
    finally:
        decisions.reset(token)
        run.elapsed_ms = round((perf_counter() - started) * 1000, 3)
