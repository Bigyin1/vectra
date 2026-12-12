"""Compare PySlang compilations before and after ordering or pruning inputs."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from .compiler import syntax_members, user_packages

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import BufferID, ConstantValue, SourceLocation, SourceManager
    from pyslang.ast import (
        Compilation,
        DefinitionSymbol,
        PackageSymbol,
        ParameterSymbol,
        TypeParameterSymbol,
    )
    from pyslang.driver import Driver

    from .compiler import CompiledInputs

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
    from pyslang.syntax import CSTJsonMode

    active = []
    for tree in compilation.getSyntaxTrees():
        for node in syntax_members(tree):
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


def _unresolved_macros(model: Compilation) -> tuple[SourceLocation, ...]:
    from pyslang import Diags

    return tuple(d.location for d in model.getAllDiagnostics() if d.code == Diags.UnknownDirective)


def _repair_tokens(
    compiled: CompiledInputs, missing: set[tuple[Path, int]]
) -> dict[Path, list[str]]:
    """Compare active tokens except expansions at originally missing macro calls."""
    from pyslang.parsing import Token, TokenKind

    manager = compiled.model.sourceManager
    plain = {buffer for buffer, text in compiled.design_buffers() if "`" not in text}
    result: dict[Path, list[str]] = {}

    def collect(item: object) -> None:
        # Slang recovers a missing type with a placeholder instead of a missing token.
        if not isinstance(item, Token) or item.isMissing or item.kind == TokenKind.Placeholder:
            return
        if manager.isMacroLoc(item.location) and _location(manager, item.location) in missing:
            return
        tokens.append(item.rawText)

    for member in compiled.design_members(skip=plain):
        path, _ = _location(manager, member.sourceRange.start)
        tokens = result.setdefault(path, [])
        member.visit(collect)
    return result


def changed_after_repair(before: CompiledInputs, after: CompiledInputs) -> list[Path]:
    """Find files whose active tokens changed outside the missing expansions."""
    missing = {
        _location(before.model.sourceManager, loc) for loc in _unresolved_macros(before.model)
    }
    original = _repair_tokens(before, missing)
    final = _repair_tokens(after, missing)
    # A newly promoted header may introduce its own package declarations.
    added = after.owners.keys() - before.owners.keys()
    paths = original.keys() | (final.keys() - added)
    return sorted(path for path in paths if original.get(path) != final.get(path))


def _missing_parameter_macro(
    symbol: ParameterSymbol | TypeParameterSymbol, missing: tuple[SourceLocation, ...]
) -> bool:
    # Slang can recover a missing type as logic or a broken vector range as [-1:0].
    # A shared type affects all declarators, an initializer affects only its own.
    node = symbol.syntax
    if node is None:
        return False
    own = node.sourceRange
    declaration = node.parent
    start = declaration.sourceRange.start
    first = declaration.declarators[0].sourceRange.start
    return _contains_macro(missing, start, first) or _contains_macro(missing, own.start, own.end)


def _contains_macro(
    missing: tuple[SourceLocation, ...], start: SourceLocation, end: SourceLocation
) -> bool:
    return any(
        start.buffer == loc.buffer == end.buffer and start.offset <= loc.offset < end.offset
        for loc in missing
    )


def _package_values(
    package: PackageSymbol, missing: tuple[SourceLocation, ...] = ()
) -> dict[str, tuple[str, ConstantValue | None]]:
    from pyslang.ast import ParameterSymbol, TypeParameterSymbol

    values: dict[str, tuple[str, ConstantValue | None]] = {}
    for symbol in package:
        if not isinstance(symbol, (ParameterSymbol, TypeParameterSymbol)):
            continue
        if missing and _missing_parameter_macro(symbol, missing):
            continue
        if isinstance(symbol, TypeParameterSymbol):
            values[symbol.name] = (str(symbol.targetType.type), None)
        elif value := symbol.value:
            values[symbol.name] = (str(symbol.type), value)
    return values


def package_change(
    before: Compilation, after: Compilation, *, repairing: bool = False
) -> str | None:
    """Compare the package defaults and constants that module snapshots miss."""
    previous = user_packages(before)
    current = user_packages(after)
    if not repairing and previous.keys() != current.keys():
        return "changed the set of packages"
    missing = _unresolved_macros(before) if repairing and previous else ()
    for name in sorted(previous.keys() & current.keys()):
        if reason := _compare_package(previous[name], current[name], missing, repairing=repairing):
            return reason
    return None


def _package_settings(package: PackageSymbol) -> tuple[str, str, str]:
    return str(package.timeScale), package.defaultNetType.name, package.defaultLifetime.name


def _compare_package(
    old: PackageSymbol, new: PackageSymbol, missing: tuple[SourceLocation, ...], *, repairing: bool
) -> str | None:
    if _package_settings(old) != _package_settings(new):
        return f"changed compiler settings for package {old.name}"
    original = _package_values(old, missing)
    final = _package_values(new)
    if not repairing and original.keys() != final.keys():
        return f"changed parameters of package {old.name}"
    for key in sorted(original.keys() & final.keys()):
        if original[key] != final[key]:
            return f"changed the value or type of {old.name}::{key}"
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
