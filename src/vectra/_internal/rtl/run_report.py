"""Optional YAML snapshots of RTL inputs and the decisions made while preparing them."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING
from urllib.parse import quote

import yaml  # type: ignore[import-untyped]

from ...api.errors import SingleUnitCheckError
from .report import source_list_yaml

if TYPE_CHECKING:
    from pathlib import Path

    from ...api.config import VectraConfig
    from ...api.rtl import SourceList
    from ..dependency_graph import Graph
    from .single_unit.reduction import SingleUnitReport


@dataclass
class Decisions:
    report: SingleUnitReport | None = None
    checked: bool = False
    constraints: list[dict[str, str]] = field(default_factory=list)
    suppressed: dict[str, str] = field(default_factory=dict)
    reduction_fallback: str | None = None


decisions: ContextVar[Decisions | None] = ContextVar("rtl_decisions", default=None)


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


def _dump(path: Path, data: dict[str, object]) -> None:
    with path.open("w", encoding="utf-8") as stream:
        yaml.safe_dump(data, stream, sort_keys=False, allow_unicode=True)


def _difference(paths: tuple[Path, ...], others: tuple[Path, ...]) -> list[str]:
    exclude = set(others)
    return [str(path) for path in paths if path not in exclude]


@dataclass
class _Run:
    inputs: SourceList
    output: SourceList | None = None
    errors: tuple[str, ...] = ()
    elapsed_ms: float = 0.0

    def summary(self, trace: Decisions) -> dict[str, object]:
        report = trace.report
        data: dict[str, object] = {
            "elapsed_ms": self.elapsed_ms,
            "input_files": list(map(str, self.inputs.files)),
            "constraints": trace.constraints,
            "order_errors": list(report.order_errors) if report else [],
            "design_errors": list(report.design_errors) if report else [],
            "order_warnings": list(report.order_warnings) if report else [],
            "design_warnings": list(report.design_warnings) if report else [],
            "suppressed_modules": trace.suppressed,
            "diagnostics": list(self.errors or (report.diagnostics if report else ())),
            "reduction_fallback": trace.reduction_fallback,
            "unused_files": list(map(str, report.unused_files)) if report else [],
            "unused_vlibs": list(map(str, report.unused_vlibs)) if report else [],
            "unused_incdirs": list(map(str, report.unused_incdirs)) if report else [],
        }
        if self.output is not None:
            data.update(
                output_files=list(map(str, self.output.files)),
                removed_files=_difference(self.inputs.files, self.output.files),
                removed_vlibs=_difference(self.inputs.vlibs, self.output.vlibs),
                removed_incdirs=_difference(self.inputs.incdirs, self.output.incdirs),
            )
        return data


@contextmanager
def report_run(
    config: VectraConfig, graph: Graph, inputs: SourceList, bench: str | None
) -> Iterator[_Run]:
    reports = config.reports
    directory = reports.directory.expanduser()
    if bench is not None:
        directory /= "tb-" + quote(bench, safe="")
    directory.mkdir(parents=True, exist_ok=True)
    if reports.dependency_tree:
        _dump(directory / "dependency-tree.yaml", _tree(graph))
    run = _Run(inputs)
    trace = Decisions() if reports.single_unit else None
    try:
        with _capture(run, trace):
            yield run
    finally:
        if trace is not None:
            options = config.single_unit
            status = "passed" if trace.checked else "prepared"
            _dump(
                directory / "single-unit.yaml",
                {
                    "status": "failed" if run.errors else status,
                    "target": inputs.target,
                    "tops": list(inputs.tops),
                    "options": options.model_dump(mode="json"),
                    **run.summary(trace),
                },
            )
        if reports.compile_inputs:
            path = directory / "compile-inputs.yaml"
            if run.output is None:
                _dump(path, {"status": "failed", "diagnostics": list(run.errors)})
            else:
                path.write_text(source_list_yaml(run.output), encoding="utf-8")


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
        run.errors = (str(error),)
        raise
    finally:
        decisions.reset(token)
        run.elapsed_ms = round((perf_counter() - started) * 1000, 3)
