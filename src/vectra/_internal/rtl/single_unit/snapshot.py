"""Summarize PySlang's compilation for single-unit input pruning."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, SourceLocation, SourceManager
    from pyslang.ast import Compilation, DefinitionSymbol
    from pyslang.driver import Driver

_Definition = tuple[str, "Path", int, int, str, str, str, str, bool]
_Export = tuple[str, "Path", int, str]
_Member = tuple["Path", bytes]


@dataclass(frozen=True)
class SingleUnitSnapshot:
    """Active syntax, elaborated definitions, and loaded source files."""

    members: tuple[_Member, ...]
    loaded: frozenset[Path]
    definitions: tuple[_Definition, ...]
    exports: tuple[_Export, ...]


def _location(manager: SourceManager, location: SourceLocation) -> tuple[Path, int]:
    expanded = manager.getFullyExpandedLoc(location) if location else location
    return manager.getFullPath(expanded.buffer), expanded.offset


def _members_snapshot(driver: Driver, compilation: Compilation) -> tuple[_Member, ...]:
    from pyslang.syntax import CompilationUnitSyntax, CSTJsonMode

    active = []
    for tree in compilation.getSyntaxTrees():
        root = tree.root
        nodes = root.members if isinstance(root, CompilationUnitSyntax) else (root,)
        for node in nodes:
            path, _ = _location(driver.sourceManager, node.sourceRange.start)
            tokens = node.to_json(CSTJsonMode.SimpleTokens)
            active.append((path, sha256(tokens.encode()).digest()))
    return tuple(active)


def _directive_state(definition: DefinitionSymbol) -> tuple[str, str, str, str, bool]:
    return (
        str(definition.timeScale),
        definition.defaultNetType.name,
        definition.unconnectedDrive.name,
        definition.defaultLifetime.name,
        definition.cellDefine,
    )


def directive_states(
    compilation: Compilation,
) -> dict[tuple[str, Path], tuple[str, str, str, str, bool]]:
    """Compare declaration settings independently of elaboration success."""
    return {
        (
            definition.name,
            _location(compilation.sourceManager, definition.location)[0],
        ): _directive_state(definition)
        for definition in compilation.getDefinitions()
    }


def _live_definitions(compilation: Compilation) -> tuple[_Definition, ...]:
    return tuple(
        sorted(
            (
                definition.name,
                *_location(compilation.sourceManager, definition.location),
                definition.instanceCount,
                *_directive_state(definition),
            )
            for definition in compilation.getDefinitions()
            if definition.instanceCount
        )
    )


def _dpi_exports(compilation: Compilation) -> tuple[_Export, ...]:
    return tuple(
        sorted(
            (
                export.cIdentifier,
                *_location(compilation.sourceManager, export.subroutine.location),
                export.subroutine.name,
            )
            for export in compilation.getDPIExports()
        )
    )


def capture_single_unit(
    driver: Driver, compilation: Compilation, *, buffers: list[BufferID] | None = None
) -> SingleUnitSnapshot:
    """Capture active tokens and elaboration facts for comparing two compilations."""
    from pyslang import BufferKind

    manager = driver.sourceManager
    paths = (
        manager.getFullPath(buffer)
        for buffer in (manager.getAllBuffers() if buffers is None else buffers)
        if manager.getBufferKind(buffer)
        in {BufferKind.DesignFile, BufferKind.LibraryFile, BufferKind.IncludeFile}
    )
    # Slang also exposes synthetic buffers for built-in definitions and command-line options.
    loaded = frozenset(path for path in paths if path.is_absolute())
    return SingleUnitSnapshot(
        _members_snapshot(driver, compilation),
        loaded,
        _live_definitions(compilation),
        _dpi_exports(compilation),
    )
