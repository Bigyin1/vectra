"""Record one explicit Slang invocation for CLI users."""

from __future__ import annotations

import logging
from dataclasses import asdict
from itertools import islice
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import uuid4

import yaml  # type: ignore[import-untyped]

from vectra.api.config import LogLevel
from vectra.api.errors import CatalogError
from vectra_rtl._internal.slang import debug
from vectra_rtl._internal.slang.diagnostics import SlangReport
from vectra_rtl._internal.slang.timing import SlangRun, utc_now

if TYPE_CHECKING:
    from pathlib import Path

    from vectra_rtl._internal.model import SourceList
    from vectra_rtl.config import RtlConfig

log = logging.getLogger("vectra." + __name__)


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


def write_report(path: Path, config: RtlConfig, trace: SlangRun, report: SlangReport) -> None:
    """Write a fresh result for successful and failed checks alike."""
    limit = None if config.log_level == LogLevel.DEBUG else config.diagnostics.max_items
    data = {
        "status": "failed" if report.failed else "passed",
        "run_id": uuid4().hex,
        "started_at": trace.started_at,
        "generated_at": utc_now(),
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
