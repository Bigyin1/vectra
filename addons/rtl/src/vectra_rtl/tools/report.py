"""Record one explicit Slang invocation for CLI users."""

from __future__ import annotations

import logging
from dataclasses import asdict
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

    from vectra.api.config import VectraConfig
    from vectra_rtl._internal.model import SourceList
    from vectra_rtl._internal.slang.options import SlangOptions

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


def _details(inputs: SourceList, trace: SlangRun, *, verbose: bool) -> dict[str, object]:
    data: dict[str, object] = {
        "target": inputs.target,
        "tops": list(inputs.tops),
        "incdirs": list(map(str, inputs.incdirs)),
        "vlibs": list(map(str, inputs.vlibs)),
        "target_overrides": [asdict(item) for item in inputs._layout.target_overrides],
        "auto_incdirs_overrides": dict(inputs._layout.auto_incdirs_overrides),
        "timings_ms": {name: round(ms, 3) for name, ms in trace.timings.items()},
        "context": dict(inputs.context),
        "auto_incdirs": inputs._layout.auto_incdirs,
        "defines": list(inputs.defines),
        "blackbox_files": list(map(str, inputs.blackbox_files)),
        "blackbox_vlibs": list(map(str, inputs.blackbox_vlibs)),
        "suppressed_modules": trace.suppressed,
    }
    if trace.output is not None:
        data["output_files"] = list(map(str, trace.output.files))
    if verbose and trace.output is not None and trace.compiled is not None:
        data["source_groups"] = _source_groups(inputs)
        data["package_moves"] = [
            {"file": str(path), "from": old, "to": new, "reason": reason}
            for path, old, new, reason in debug.moves(inputs.files, trace.output)
        ]
        data["includes"] = list(debug.include_events(trace.compiled))
    return data


def _diagnostic_fields(report: SlangReport, warning_limit: int | None) -> dict[str, object]:
    diagnostics = []
    warnings = 0
    for issue in report.visible_issues:
        if issue.severity == "warning":
            warnings += 1
            if warning_limit is not None and warnings > warning_limit:
                continue
        diagnostics.append(issue.record())
    return {
        "summary": asdict(report.totals),
        "diagnostics": diagnostics,
        "warnings_omitted": 0 if warning_limit is None else max(0, warnings - warning_limit),
    }


def write_report(
    path: Path, config: VectraConfig, trace: SlangRun, report: SlangReport, *, options: SlangOptions
) -> None:
    """Write a fresh result for successful and failed checks alike."""
    verbose = config.log_level == LogLevel.DEBUG
    data = {
        "status": "failed" if report.failed else "passed",
        "run_id": uuid4().hex,
        "started_at": trace.started_at,
        "generated_at": utc_now(),
        "elapsed_ms": round((perf_counter() - trace.start) * 1000, 3),
        **_diagnostic_fields(report, None if verbose else config.diagnostics.max_items),
        "timescale": options.timescale,
        "tool_cwd": str(options.tool_cwd) if options.tool_cwd else None,
        "options": {
            "single_unit": trace.inputs.single_unit if trace.inputs else None,
            "sort_packages": trace.inputs._layout.sort_packages if trace.inputs else None,
            **options.model_dump(mode="json", exclude={"tool_cwd", "timescale"}),
        },
    }
    if trace.inputs is not None:
        data.update(_details(trace.inputs, trace, verbose=verbose))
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
