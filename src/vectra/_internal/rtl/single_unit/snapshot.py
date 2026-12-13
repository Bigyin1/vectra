"""Compare PySlang compilations before and after ordering or pruning inputs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import source_location
from . import debug
from .compiler import raw_errors, syntax_members, user_packages

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import ConstantValue, SourceLocation, SourceManager
    from pyslang.ast import (
        Compilation,
        DefinitionSymbol,
        PackageSymbol,
    )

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


def _members_snapshot(compilation: Compilation) -> tuple[_Member, ...]:
    from pyslang.syntax import CSTJsonMode

    active = []
    for tree in compilation.getSyntaxTrees():
        for node in syntax_members(tree):
            path, _ = _location(compilation.sourceManager, node.sourceRange.start)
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
        if not isinstance(symbol, (ParameterSymbol, TypeParameterSymbol)):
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
    for name in sorted(previous.keys() & current.keys()):
        if reason := _compare_package(previous[name], current[name], repairing=repairing):
            return reason
    return None


def _package_settings(package: PackageSymbol) -> tuple[str, str, str]:
    return str(package.timeScale), package.defaultNetType.name, package.defaultLifetime.name


def _compare_package(old: PackageSymbol, new: PackageSymbol, *, repairing: bool) -> str | None:
    if _package_settings(old) != _package_settings(new):
        return f"changed compiler settings for package {old.name}"
    original = _package_values(old)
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


def capture_single_unit(compiled: CompiledInputs) -> SingleUnitSnapshot:
    """Capture active tokens and elaboration facts for comparing two compilations."""
    from pyslang import BufferKind

    compilation = compiled.model
    manager = compiled.driver.sourceManager
    paths = (
        manager.getFullPath(buffer)
        for buffer in compiled.buffers
        if manager.getBufferKind(buffer)
        in {BufferKind.DesignFile, BufferKind.LibraryFile, BufferKind.IncludeFile}
    )
    # Slang also exposes synthetic buffers for built-in definitions and command-line options.
    loaded = frozenset(path for path in paths if path.is_absolute())
    return SingleUnitSnapshot(
        _members_snapshot(compilation),
        loaded,
        _live_definitions(compilation),
        _dpi_exports(compilation),
    )


def _syntax_by_file(members: tuple[_Member, ...]) -> dict[Path, list[bytes]]:
    syntax: dict[Path, list[bytes]] = defaultdict(list)
    for path, digest in members:
        syntax[path].append(digest)
    return syntax


def _check_syntax(before: tuple[_Member, ...], after: tuple[_Member, ...]) -> None:
    # A package move can change the order of files, never the tokens within a file.
    old, new = _syntax_by_file(before), _syntax_by_file(after)
    if old != new:
        changed = sorted(path for path in old.keys() | new.keys() if old.get(path) != new.get(path))
        paths = ", ".join(map(source_location, changed[:3]))
        raise InvalidPackage(
            f"Moving packages changes active syntax in {paths}. Set the order explicitly."
        )


def verify_package_order(
    original: CompiledInputs, result: CompiledInputs, *, repairing: bool
) -> None:
    """Check that moving a package preserved the meaning of the active inputs."""
    debug.log.debug("Checking reordered design against the original compilation")
    if reason := package_change(original.model, result.model, repairing=repairing):
        raise InvalidPackage(
            f"Ambiguous single-unit order: reordering {reason}. "
            "List the files explicitly in the intended order."
        )
    if repairing:
        # Elaboration errors make instance counts unreliable. Compare only
        # active tokens and settings on declarations present in both parses.
        _check_syntax(_members_snapshot(original.model), _members_snapshot(result.model))
        _verify_directives(original, result)
        return
    before, after = capture_single_unit(original), capture_single_unit(result)
    _check_syntax(before.members, after.members)
    if (before.definitions, before.exports, before.loaded) != (
        after.definitions,
        after.exports,
        after.loaded,
    ) or raw_errors(original) != raw_errors(result):
        raise InvalidPackage("Moving packages changes the active design. Set the order explicitly.")


def _verify_directives(original: CompiledInputs, result: CompiledInputs) -> None:
    before = directive_states(original.model)
    for key, state in directive_states(result.model).items():
        if key in before and before[key] != state:
            name, path = key
            raise InvalidPackage(
                f"Ambiguous single-unit order changes compiler directives for {name} "
                f"in {source_location(path)}. List the files explicitly in the intended order."
            )
