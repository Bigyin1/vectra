"""Bounded human-readable presentation for slang."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from textwrap import indent

import typer

from .._internal.log_sections import error_limit, item_limit, strip_ansi_colors
from .._internal.rtl.ordering import prepare_inputs
from .._internal.rtl.slang.diagnostics import Rollup
from .._internal.rtl.slang.pipeline import check_sources
from .._internal.rtl.slang.timing import slang_run, timed
from ..api.config import LogLevel, VectraConfig
from ..api.errors import CatalogError
from ..api.rtl import SourceList
from ..api.slang import RtlDiagnostic, SlangOptions, SlangReport
from ._slang_report import write_report


def run_check(
    load_inputs: Callable[[], SourceList],
    config: VectraConfig,
    output: Path | None,
    *,
    local_only: bool | None,
) -> None:
    """Capture input errors and Slang diagnostics in the same CLI report."""

    options = SlangOptions.from_config(config)
    if local_only is not None:
        options = options.model_copy(update={"local_only": local_only})
    with slang_run() as trace:
        try:
            trace.inputs = load_inputs()
            with timed("package_order"):
                ordered = prepare_inputs(trace.inputs, sort_packages=config.sort_packages)
            report = check_sources(ordered, options=options, trace=trace)
        except (CatalogError, OSError, ValueError, TypeError) as error:
            text = str(error)
            issue = RtlDiagnostic(
                "order_errors", "InputError", strip_ansi_colors(text), rendered=text
            )
            report = SlangReport((issue,))
    show_check(report, single_unit=config.single_unit, verbose=config.log_level == LogLevel.DEBUG)
    write_report((output or options.report).expanduser(), config, trace, report, options=options)
    if report.failed:
        raise typer.Exit(1)


def _groups(issues: list[RtlDiagnostic]) -> list[list[RtlDiagnostic]]:
    groups: dict[tuple[str, str, str, str], list[RtlDiagnostic]] = defaultdict(list)
    for item in issues:
        # A parse limit already summarizes a single file. Keep its location visible.
        cause = item.rendered if item.occurrences > 1 else item.message
        key = (item.origin, item.component or "unattributed", item.code, cause)
        groups[key].append(item)
    return list(groups.values())


def _show_groups(groups: list[list[RtlDiagnostic]], *, verbose: bool) -> None:
    previous = None
    for items in sorted(groups, key=lambda group: (group[0].origin, group[0].component or "")):
        first = items[0]
        origin, component = first.origin, first.component or "unattributed"
        if previous != (origin, component):
            typer.echo(f"  {component} ({origin})", err=True)
            previous = (origin, component)
        count = f" x {len(items)}" if len(items) > 1 else ""
        typer.echo(f"    {first.code}{count}", err=True)
        for item in items[: item_limit()] if verbose else items[:1]:
            typer.echo(indent(item.rendered or item.message, "      "), err=True)


def _details(report: SlangReport, *, verbose: bool) -> None:
    errors = error_limit()
    for group, title in (
        ("order_errors", "File order and input errors"),
        ("design_errors", "Design errors"),
        ("order_warnings", "File order and input warnings"),
        ("design_warnings", "Design warnings"),
    ):
        items = [i for i in report.visible_issues if i.group == group]
        if group == "design_warnings" and not verbose and items:
            typer.echo(f"{title} ({len(items)}). Use debug logging for details.", err=True)
            continue
        limit = errors if group.endswith("errors") else item_limit()
        groups = _groups(items)
        shown = groups[:limit]
        if groups:
            typer.echo(title, err=True)
            _show_groups(shown, verbose=verbose)
        if errors is not None and group.endswith("errors"):
            errors -= len(shown)
        if omitted := len(groups) - len(shown):
            noun = "group" if omitted == 1 else "groups"
            typer.echo(f"  ... (+{omitted} more {items[0].severity} {noun})", err=True)


def _repeated_errors(rollup: Rollup, report: SlangReport) -> None:
    if any(i.code == "ParseErrorLimit" for i in report.visible_issues):
        return
    repeated = [
        (code, message, count)
        for (severity, code, message), count in rollup.causes.most_common()
        if severity == "error" and count > 1
    ]
    if repeated:
        typer.echo("  Repeated errors", err=True)
        for code, message, count in repeated[: item_limit()]:
            typer.echo(f"    {count} x {code}  {message}", err=True)


def _summary(report: SlangReport) -> None:
    rollup = report._summary
    typer.echo(f"Summary  errors={rollup.total.errors}  warnings={rollup.total.warnings}", err=True)
    for origin, counts in rollup.origins.items():
        if counts.errors + counts.warnings == 0:
            continue
        if report.local_only and origin == "inherited":
            typer.echo(
                f"  Hidden dependency diagnostics  errors={counts.errors}  "
                f"warnings={counts.warnings}  (use --all-packages to show)",
                err=True,
            )
            continue
        typer.echo(f"  {origin}  errors={counts.errors}  warnings={counts.warnings}", err=True)
        rows = [(ref, c) for (ref, key), c in rollup.components.items() if key == origin]
        rows.sort(key=lambda row: (row[1].errors, row[1].warnings), reverse=True)
        for ref, count in rows[: item_limit()]:
            typer.echo(
                f"    {ref or 'unattributed'}  errors={count.errors}  warnings={count.warnings}",
                err=True,
            )
        if len(rows) > item_limit():
            typer.echo(f"    ... (+{len(rows) - item_limit()} more components)", err=True)
    _repeated_errors(rollup, report)


def show_check(report: SlangReport, *, single_unit: bool, verbose: bool) -> None:
    mode = "Single-unit" if single_unit else "Multi-unit"
    if report.failed:
        typer.echo(f"Error: {mode} compilation failed", err=True)
    _details(report, verbose=verbose)
    if not report.failed:
        typer.echo(f"{mode} compilation passed")
    _summary(report)
