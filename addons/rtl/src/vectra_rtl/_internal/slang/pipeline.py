"""Share package preparation and the final parse between ordering and checking."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage

from ..model import SourceList, SourceOrderBlock
from . import debug
from .compilation import CompiledInputs
from .diagnostics import RtlDiagnostic, SlangReport
from .driver import compile_sources
from .parse_limit import ParseErrorLimit
from .timing import SlangRun, timed

if TYPE_CHECKING:
    from pathlib import Path


log = logging.getLogger("vectra.api.slang")


def _require_top(sources: SourceList) -> None:
    """Prevent Slang from selecting all uninstantiated modules as implicit roots."""
    if not sources.tops:
        raise InvalidPackage(
            f"RTL validation requires a top for target {sources.target!r}. "
            "Pass TOP to slang or set tops for this target in sources.yaml."
        )


def _has_inputs(sources: SourceList) -> bool:
    """Allow empty library components, but require a design file for a selected top."""
    if sources._has_selected_tops and not sources._analysis_files:
        if sources.blackbox_files:
            raise InvalidPackage("PySlang requires a top outside blackbox File Sets")
        if sources.encrypted_files:
            raise InvalidPackage("PySlang requires an unencrypted RTL source for the selected top")
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. A top requires HDL sources in add. "
            "Use vlibs only for instance lookup."
        )
    return bool(sources._analysis_files)


def _sortable_groups(sources: SourceList) -> dict[Path, int]:
    """Map files to their File Set, skipping groups that cannot change."""
    groups = sources._layout.groups or (SourceOrderBlock(sources.files),)
    sortable = {}
    for index, group in enumerate(groups):
        if len(group.files) > 1:
            sortable.update(dict.fromkeys(group.files, index))
    for path in sources._skipped_files:
        sortable.pop(path, None)
    return sortable


def _compile(
    sources: SourceList, groups: dict[Path, int], *, announce: bool
) -> tuple[SourceList, CompiledInputs, tuple[RtlDiagnostic, ...]]:
    from .packages import active_packages, forward_references, prepare_packages
    from .validation import sorting_warnings

    if groups:
        with debug.operation("sort_packages", sources):
            sources, original, compiled = prepare_packages(sources, groups)
            early = tuple(forward_references(compiled))
            warnings = tuple(sorting_warnings(original, compiled, early))
            if warnings:
                sources = replace(sources, _order_warnings=warnings)
            visible = SlangReport(
                warnings + early, local_only=sources.slang.local_only
            ).visible_issues
            if announce and visible and log.isEnabledFor(logging.WARNING):
                log.warning(
                    "File order warning: %s",
                    "\n".join(i.rendered or i.message for i in visible),
                )
    else:
        with timed("initial_compile"):
            compiled = compile_sources(sources)
            sources = active_packages(sources, compiled)
            early = () if announce else tuple(forward_references(compiled))
    if log.isEnabledFor(logging.DEBUG):
        debug.listing("Active package files", sources.package_files)
    return sources, compiled, early


def prepare_inputs(sources: SourceList, *, sort_packages: bool) -> SourceList:
    from .validation import require_tops

    if not _has_inputs(sources):
        return sources
    groups = _sortable_groups(sources) if sort_packages else {}
    try:
        ordered, compiled, _ = _compile(sources, groups, announce=True)
    except ParseErrorLimit as error:
        log.warning("Keeping original inputs without package sorting or top validation.\n%s", error)
        return sources
    require_tops(ordered, compiled, strict=False)
    return ordered


def check_sources(
    sources: SourceList, *, sort_packages: bool, trace: SlangRun | None = None
) -> SlangReport:
    from .validation import check_messages, require_tops

    _require_top(sources)
    _has_inputs(sources)
    groups = _sortable_groups(sources) if sort_packages else {}
    with debug.operation("run_slang", sources):
        try:
            ordered, compiled, early = _compile(sources, groups, announce=False)
        except ParseErrorLimit as error:
            return error.report
        if trace is not None:
            trace.output = ordered
            trace.compiled = compiled
        with timed("diagnostics"):
            require_tops(ordered, compiled, strict=True)
            issues = early + ordered._order_warnings + tuple(check_messages(compiled))
            if trace is not None and compiled.missing:
                trace.suppressed = {
                    **dict.fromkeys(sorted(compiled.blackboxed), "blackbox"),
                    **{
                        name: f"{f.component}/{f.name}"
                        for name, f in sorted(compiled.omitted.items())
                    },
                }
            return SlangReport(issues, local_only=sources.slang.local_only)
