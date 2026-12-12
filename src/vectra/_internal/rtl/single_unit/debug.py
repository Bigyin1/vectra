"""Debug-only observations of the single-unit compiler and its ordering decisions."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from platform import python_version
from time import perf_counter
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import error_limit, item_limit, section, source_location
from ..run_report import decisions

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator

    from pyslang import Diagnostic
    from pyslang.driver import Driver

    from ....api.rtl import SourceList, _OmittedFileset
    from .compiler import CompiledInputs
    from .macros import MacroInventory

log = logging.getLogger("vectra.api.single_unit")


def _display(item: object) -> str:
    return source_location(item) if isinstance(item, Path) else str(item)


def preview(items: Collection[object]) -> str:
    """Keep long lists bounded without losing counts or reordering suggestions."""
    examples = ", ".join(_display(item) for item in islice(items, item_limit()))
    if len(items) > item_limit():
        examples += f", ... (+{len(items) - item_limit()} more)"
    return f"{len(items)} [{examples}]"


def listing(title: str, items: Collection[object]) -> None:
    """Give each file or ordering constraint its own line in a foldable group."""
    with section(log, "%s: %d", title, len(items)):
        for item in islice(items, item_limit()):
            log.debug("%s", _display(item))
        if len(items) > item_limit():
            log.debug("... (+%d more)", len(items) - item_limit())


@contextmanager
def operation(name: str, sources: SourceList) -> Iterator[None]:
    """Mark each public call, including calls made directly by a flow."""
    if not log.isEnabledFor(logging.DEBUG):
        yield
        return
    started = perf_counter()
    try:
        with section(
            log,
            "%s start %s Python=%s target=%s tops=%s files=%d",
            name,
            datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            python_version(),
            sources.target,
            preview(sources.tops),
            len(sources.files),
        ):
            _inputs(sources)
            yield
    except InvalidPackage as error:
        log.debug(
            "%s stopped after %.1f ms: %s",
            name,
            (perf_counter() - started) * 1000,
            str(error).partition("\n")[0],
        )
        raise
    except Exception:
        log.debug("%s failed unexpectedly", name, exc_info=True)
        raise
    log.debug("%s finished in %.1f ms", name, (perf_counter() - started) * 1000)


def _inputs(sources: SourceList) -> None:
    with section(log, "Single-unit inputs"):
        listing("Files", sources.files)
        listing("Package files", sources.package_files)
        listing("Include directories", sources.incdirs)
        listing("Verilog libraries", sources.vlibs)
        listing("Explicit exclusions", sources.excluded_files)
        listing(
            "Omitted File Sets",
            [
                f"{item.component}/{item.name} ({len(item.files)} files)"
                for item in sources._omitted_filesets
            ],
        )
        log.debug(
            "Define names=%s blackboxes=%s",
            preview([entry.partition("=")[0] for entry in sources.defines]),
            preview(sources.blackboxes),
        )


def diagnostics(driver: Driver, errors: list[Diagnostic]) -> None:
    """Summarize intermediate errors without dumping the HDL text for each attempt."""
    manager = driver.sourceManager
    with section(log, "PySlang errors before omission filtering: %d", len(errors)):
        for error in errors[: error_limit() or item_limit()]:
            where = "<no location>"
            if error.location and manager.getLineNumber(error.location):
                loc = manager.getFileLoc(error.location)
                path = manager.getFullPath(loc.buffer)
                where = source_location(
                    path, manager.getLineNumber(loc), manager.getColumnNumber(loc)
                )
            log.debug("%s %s %s", where, error.code, driver.diagEngine.formatMessage(error))


def unknown_modules(
    missing: set[str], blackboxes: set[str], omitted: dict[str, _OmittedFileset], target: str
) -> None:
    with section(log, "Unknown modules: %d", len(missing)):
        log.debug("Blackboxed: %s", preview(sorted(missing & blackboxes)))
        listing(
            "Unselected",
            [
                f"{name} from {item.component}, File Set {item.name!r} (target {target})"
                for name, item in sorted(omitted.items())
            ],
        )
        log.debug("Unresolved: %s", preview(sorted(missing - blackboxes - omitted.keys())))


def includes(compiled: CompiledInputs) -> None:
    manager = compiled.driver.sourceManager
    active = sum(compiled.includes.values())
    with section(
        log, "Include events: entered=%d skipped=%d", active, len(compiled.includes) - active
    ):
        for buffer, entered in islice(compiled.includes.items(), item_limit()):
            parent = manager.getFileLoc(manager.getIncludedFrom(buffer))
            log.debug(
                "%s %s %s",
                source_location(manager.getFullPath(parent.buffer), manager.getLineNumber(parent)),
                "included" if entered else "skipped",
                source_location(manager.getFullPath(buffer)),
            )


def constraints(
    inventory: MacroInventory | None,
    files: tuple[Path, ...],
    edges: Iterable[tuple[Path, Path, str]],
) -> None:
    trace = decisions.get()
    if trace is None and not log.isEnabledFor(logging.DEBUG):
        return
    if inventory is not None and log.isEnabledFor(logging.DEBUG):
        log.debug(
            "Macro analysis: read names=%d written names=%d shared=%d barriers=%s effects=%d",
            len(inventory.reads),
            len(inventory.writes),
            len(inventory.shared_defines),
            preview(sorted(inventory.barriers)),
            len(inventory.unknown_effects),
        )
    positions = {path: i for i, path in enumerate(files, 1)}
    unsatisfied = []
    total = 0
    for first, second, reason in edges:
        total += 1
        if positions[first] > positions[second]:
            if trace is not None:
                trace.constraints.append(
                    {"before": str(first), "after": str(second), "reason": reason}
                )
            unsatisfied.append(f"#{positions[first]} before #{positions[second]}: {reason}")
    listing(f"Violated order constraints out of {total}", unsatisfied)


def changes(before: tuple[Path, ...], after: tuple[Path, ...]) -> None:
    if not log.isEnabledFor(logging.DEBUG) or before == after:
        return
    positions = {path: i for i, path in enumerate(before, 1)}
    moved = [
        f"{source_location(path)} #{positions[path]} -> #{i}"
        for i, path in enumerate(after, 1)
        if path in positions and positions[path] > i
    ]
    listing("Moved earlier", moved)
