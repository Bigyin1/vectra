"""Bounded human-readable presentation for slang."""

from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from textwrap import indent
from typing import Annotated

import typer

from vectra.api.catalog import Catalog
from vectra.api.config import LogLevel, VectraConfig
from vectra.api.diagnostics import error_limit, item_limit, strip_ansi_colors
from vectra.api.errors import CatalogError
from vectra.tools.common.context import catalog_for_context, command_errors
from vectra.tools.common.options import RecipeOption
from vectra_rtl import BuildContext, SourceList
from vectra_rtl._internal.ordering import prepare_inputs
from vectra_rtl._internal.resolution.resolver import resolve_sources
from vectra_rtl._internal.slang.diagnostics import Counts, RtlDiagnostic, SlangReport
from vectra_rtl._internal.slang.options import SlangOptions
from vectra_rtl._internal.slang.pipeline import check_sources
from vectra_rtl._internal.slang.timing import slang_run, timed
from vectra_rtl.providers import DEFAULT_RESOLVER, RtlResolver

from .completion import RtlTarget, _empty_build_context, rtl_top_argument
from .report import write_report


def run_check(
    load_inputs: Callable[[], SourceList],
    config: VectraConfig,
    output: Path | None,
    options: SlangOptions,
) -> SlangReport:
    """Capture input errors and Slang diagnostics in the same CLI report."""

    with slang_run() as trace:
        try:
            trace.inputs = load_inputs()
            with timed("package_order"):
                trace.output = prepare_inputs(
                    trace.inputs, sort_packages=trace.inputs._layout.sort_packages
                )
            report = check_sources(trace.output, options, trace=trace)
        except (CatalogError, OSError, ValueError, TypeError) as error:
            text = str(error)
            issue = RtlDiagnostic(
                "order_errors", "InputError", strip_ansi_colors(text), rendered=text
            )
            report = SlangReport((issue,))
    show_check(
        report,
        single_unit=trace.inputs.single_unit if trace.inputs else True,
        verbose=config.log_level == LogLevel.DEBUG,
    )
    write_report(
        (output or Path(".vectra/reports/slang.yaml")).expanduser(),
        config,
        trace,
        report,
        options=options,
    )
    return report


def _groups(issues: list[RtlDiagnostic]) -> list[list[RtlDiagnostic]]:
    groups: dict[tuple[str, str, str, str], list[RtlDiagnostic]] = defaultdict(list)
    for item in issues:
        key = (item.origin, item.component or "unattributed", item.code, item.message)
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


def _repeated_errors(report: SlangReport) -> None:
    causes = Counter(
        (item.code, item.message) for item in report.visible_issues if item.severity == "error"
    )
    if not any(count > 1 for count in causes.values()):
        return
    typer.echo("  Repeated errors", err=True)
    for (code, message), count in causes.most_common(item_limit()):
        if count > 1:
            typer.echo(f"    {count} x {code}  {message}", err=True)


def _summary(report: SlangReport) -> None:
    total = report.totals
    typer.echo(f"Summary  errors={total.errors}  warnings={total.warnings}", err=True)
    for origin in ("local", "inherited", "unknown"):
        counts = Counts()
        components: dict[str | None, Counts] = defaultdict(Counts)
        for issue in report.issues:
            if issue.origin == origin:
                counts.add(issue)
                components[issue.component].add(issue)
        if not components:
            continue
        if report.local_only and origin == "inherited":
            typer.echo(
                f"  Hidden dependency diagnostics  errors={counts.errors}  "
                f"warnings={counts.warnings}  (use --all-packages to show)",
                err=True,
            )
            continue
        typer.echo(f"  {origin}  errors={counts.errors}  warnings={counts.warnings}", err=True)
        _show_components(components)
    _repeated_errors(report)


def _show_components(components: dict[str | None, Counts]) -> None:
    rows = sorted(
        components.items(), key=lambda row: (row[1].errors, row[1].warnings), reverse=True
    )
    for ref, count in rows[: item_limit()]:
        typer.echo(
            f"    {ref or 'unattributed'}  errors={count.errors}  warnings={count.warnings}",
            err=True,
        )
    if len(rows) > item_limit():
        typer.echo(f"    ... (+{len(rows) - item_limit()} more components)", err=True)


def show_check(report: SlangReport, *, single_unit: bool, verbose: bool) -> None:
    mode = "Single-unit" if single_unit else "Multi-unit"
    if report.failed:
        typer.echo(f"Error: {mode} compilation failed", err=True)
    _details(report, verbose=verbose)
    if not report.failed:
        typer.echo(f"{mode} compilation passed")
    _summary(report)


_SlangOutput = Annotated[
    Path | None,
    typer.Option("--output", "-o", dir_okay=False, writable=True, help="Write YAML to this file."),
]


def add_slang_command(
    app: typer.Typer,
    *,
    resolver: RtlResolver = DEFAULT_RESOLVER,
    resolver_option: tuple[str, RtlResolver] | None = None,
    catalog_factory: Callable[[typer.Context], Catalog] = catalog_for_context,
    context_factory: Callable[[typer.Context], BuildContext] = _empty_build_context,
) -> None:
    """Register a full Slang check and YAML report on a flow CLI."""

    @app.command()
    def slang(  # noqa: PLR0913 - Each option maps to a CLI parameter.
        ctx: typer.Context,
        top: Annotated[str | None, rtl_top_argument(context_factory)] = None,
        *,
        path: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = None,
        filter_inputs: Annotated[
            bool,
            typer.Option(
                resolver_option[0] if resolver_option else "--filter-inputs",
                hidden=resolver_option is None,
                help="Apply the flow's RTL branch filter.",
            ),
        ] = False,
        local_only: Annotated[
            bool,
            typer.Option(
                "--local-only/--all-packages",
                help="Hide diagnostics from dependencies. All errors still count.",
            ),
        ] = False,
        timescale: Annotated[
            str, typer.Option(help="Default timescale, or 'none' to disable.")
        ] = "1ns/1ps",
        compat_vcs: Annotated[bool, typer.Option("--compat-vcs")] = False,
        warnings: Annotated[bool, typer.Option("--warnings")] = False,
        tool_cwd: Annotated[Path, typer.Option(file_okay=False, exists=True)] = Path("."),
        local_includes: Annotated[
            bool,
            typer.Option(
                "--local-includes",
                help="Search beside the including file instead of the tool working directory.",
            ),
        ] = False,
        slang_arg: Annotated[
            list[str] | None,
            typer.Option(
                "--slang-arg", help="Additional compiler option. Repeat for multiple flags."
            ),
        ] = None,
        output: _SlangOutput = None,
    ) -> None:
        """Check the selected RTL and write a Slang diagnostics report."""
        from vectra_rtl.cli import read_rtl_recipe, vectra_config

        config = vectra_config(ctx)

        def load_inputs() -> SourceList:
            catalog = catalog_factory(ctx)
            return resolve_sources(
                catalog,
                read_rtl_recipe(catalog, path),
                top,
                target,
                context=context_factory(ctx),
                config=config,
                resolver=resolver_option[1] if filter_inputs and resolver_option else resolver,
            )

        with command_errors():
            try:
                import pyslang  # noqa: F401 - Check the optional installation before resolving Conan.
            except ImportError as error:
                raise CatalogError("Install vectra-rtl[slang] to run the slang command.") from error
            options = SlangOptions(
                local_only=local_only,
                warnings=warnings,
                compat_vcs=compat_vcs,
                timescale=None if timescale.lower() == "none" else timescale,
                tool_cwd=None if local_includes else tool_cwd.resolve(),
                args=tuple(slang_arg or ()),
            )
            if run_check(load_inputs, config, output, options).failed:
                raise typer.Exit(1)
