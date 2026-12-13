"""Debug-only observations of the RTL compiler and its ordering decisions."""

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
    from collections.abc import Collection, Iterator

    from pyslang import BufferID, Diagnostic, SourceLocation, SourceManager
    from pyslang.driver import Driver
    from pyslang.syntax import IncludeMetadata

    from ....api.rtl import SourceList, _OmittedFileset
    from .compiler import CompiledInputs

log = logging.getLogger("vectra.api.single_unit")


def _display(item: object, line: int = 0) -> str:
    return source_location(item, line) if isinstance(item, Path) else str(item)


def preview(items: Collection[object]) -> str:
    """Keep long lists bounded without losing counts or reordering suggestions."""
    examples = ", ".join(_display(item) for item in islice(items, item_limit()))
    if len(items) > item_limit():
        examples += f", ... (+{len(items) - item_limit()} more)"
    return f"{len(items)} [{examples}]"


def listing(title: str, items: Collection[object], *, line: int = 0) -> None:
    """Give each item its own line in a foldable group."""
    with section(log, "%s: %d", title, len(items)):
        for item in islice(items, item_limit()):
            log.debug("%s", _display(item, line))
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
    with section(
        log, "Single-unit inputs" if sources.single_unit else "Separate compilation units"
    ):
        listing("Files", sources.files, line=1)
        listing("Include directories", sources.incdirs)
        listing("Verilog libraries", sources.vlibs)
        if sources._has_encrypted_inputs:
            listing("Encrypted sources", sources.encrypted_files)
            listing("Encrypted Verilog libraries", sources.encrypted_vlibs)
        if sources._has_blackbox_inputs:
            listing("Blackbox sources", sources.blackbox_files)
            listing("Blackbox Verilog libraries", sources.blackbox_vlibs)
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
    """Show diagnostic locations before filtering missing modules."""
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


def includes(manager: SourceManager, events: dict[BufferID, bool]) -> None:
    active = sum(events.values())
    with section(log, "Include events: entered=%d skipped=%d", active, len(events) - active):
        for buffer, entered in islice(events.items(), item_limit()):
            parent = manager.getFileLoc(manager.getIncludedFrom(buffer))
            log.debug(
                "%s %s %s",
                source_location(manager.getFullPath(parent.buffer), manager.getLineNumber(parent)),
                "included" if entered else "skipped",
                source_location(manager.getFullPath(buffer)),
            )


def _moves(before: tuple[Path, ...], ordered: SourceList) -> Iterator[tuple[Path, int, int, str]]:
    positions = {path: i for i, path in enumerate(before, 1)}
    packages = set(ordered.package_files)
    previous = [path for path in before if path in packages]
    rank = {path: i for i, path in enumerate(ordered.package_files)}
    for index, path in enumerate(ordered.files, 1):
        if path not in packages or positions[path] == index:
            continue
        moved = previous[rank[path]] != path
        reason = "package dependency order" if moved else "package files first"
        yield path, positions[path], index, reason


def package_moves(before: tuple[Path, ...], ordered: SourceList) -> None:
    """Compare global positions before narrowing removes any inputs."""
    trace = decisions.get()
    if trace is not None:
        trace.packages_before = len(ordered.package_files)
    logging_moves = log.isEnabledFor(logging.DEBUG)
    if trace is None and not log.isEnabledFor(logging.INFO):
        return
    moves = [] if before == ordered.files else list(_moves(before, ordered))
    log.info("Package files=%d, moved=%d", len(ordered.package_files), len(moves))
    if trace is not None:
        trace.package_moves = [
            {"file": str(path), "from": old, "to": new, "reason": reason}
            for path, old, new, reason in moves
        ]
    if logging_moves and moves:
        listing(
            "Package moves",
            [
                f"{source_location(path)} #{old} -> #{new} ({reason})"
                for path, old, new, reason in moves
            ],
        )


def include_events(compiled: CompiledInputs) -> Iterator[dict[str, object]]:
    """Record the final preprocessor pass, including skipped and missing headers."""
    manager = compiled.driver.sourceManager
    # Guarded includes can have an empty metadata buffer but still have a lookup site.
    buffers = {
        site: buffer for buffer in compiled.buffers if (site := manager.getIncludedFrom(buffer))
    }
    for tree in compiled.model.getSyntaxTrees():
        for include in tree.getIncludeDirectives():
            site = include.syntax.sourceRange.start
            origin = manager.getFileLoc(site)
            buffer = include.buffer.id or buffers.get(site)
            yield _include_event(manager, origin, include, buffer)


def _include_event(
    manager: SourceManager,
    origin: SourceLocation,
    include: IncludeMetadata,
    buffer: BufferID | None,
) -> dict[str, object]:
    from .compiler import include_root

    source = manager.getFullPath(origin.buffer)
    name = Path(include.path)
    event: dict[str, object] = {
        "source": str(source),
        "line": manager.getLineNumber(origin),
        "include": include.path,
        "status": "missing",
    }
    if buffer:
        event["status"] = "loaded" if include.buffer.id else "skipped"
        event["resolved"] = str(manager.getFullPath(buffer))
        if not name.is_absolute() and (root := include_root(manager, buffer, name)):
            event["directory"] = str(root)
            event["local"] = not manager.getDisableLocalIncludes() and root == source.parent
    return event
