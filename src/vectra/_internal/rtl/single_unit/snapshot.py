"""Summarize PySlang's compilation for single-unit input pruning."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, ConstantValue, SourceLocation, SourceManager
    from pyslang.ast import Compilation, DefinitionSymbol, PackageSymbol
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


def _package_values(package: PackageSymbol) -> dict[str, tuple[str, ConstantValue | None]]:
    from pyslang.ast import ParameterSymbol, TypeParameterSymbol

    values: dict[str, tuple[str, ConstantValue | None]] = {}
    for symbol in package:
        if isinstance(symbol, ParameterSymbol):
            # A missing macro can leave an unset value until the next pass.
            value = symbol.value
            if value:
                values[symbol.name] = (str(symbol.type), value)
        elif isinstance(symbol, TypeParameterSymbol):
            values[symbol.name] = (str(symbol.targetType.type), None)
    return values


def package_change(
    before: Compilation, after: Compilation, *, repairing: bool = False
) -> str | None:
    """Compare the package defaults and constants that module snapshots miss."""
    previous = {p.name: p for p in before.getPackages() if p is not before.getStdPackage()}
    current = {p.name: p for p in after.getPackages() if p is not after.getStdPackage()}
    if not repairing and previous.keys() != current.keys():
        return "changed the set of packages"
    for name in sorted(previous.keys() & current.keys()):
        if reason := _compare_package(previous[name], current[name], repairing=repairing):
            return reason
    return None


def _compare_package(old: PackageSymbol, new: PackageSymbol, *, repairing: bool) -> str | None:
    name = old.name
    if (str(old.timeScale), old.defaultNetType.name, old.defaultLifetime) != (
        str(new.timeScale),
        new.defaultNetType.name,
        new.defaultLifetime,
    ):
        return f"changed compiler settings for package {name}"
    original, final = _package_values(old), _package_values(new)
    if not repairing and original.keys() != final.keys():
        return f"changed parameters of package {name}"
    for key, value in original.items():
        if key in final and value != final[key]:
            return f"changed the value or type of {name}::{key}"
    return None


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
