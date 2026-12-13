"""Compare PySlang compilations before and after ordering or pruning inputs."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from ...log_sections import source_location
from .compiler import module_definitions, syntax_members, user_packages
from .diagnostics import RtlDiagnostic

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pyslang import ConstantValue, SourceLocation, SourceManager
    from pyslang.ast import (
        Compilation,
        DefinitionSymbol,
        PackageSymbol,
    )
    from pyslang.syntax import SyntaxNode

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
        for definition in module_definitions(compilation)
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
    """Narrowing only needs the first reason to keep the original inputs."""
    return next(_package_changes(before, after, repairing=repairing), None)


def _package_changes(before: Compilation, after: Compilation, *, repairing: bool) -> Iterator[str]:
    previous = user_packages(before)
    current = user_packages(after)
    if not repairing and previous.keys() != current.keys():
        yield "changed the set of packages"
    for name in sorted(previous.keys() & current.keys()):
        if reason := _compare_package(previous[name], current[name], repairing=repairing):
            yield reason


def _package_settings(package: PackageSymbol) -> tuple[str, str, str]:
    return str(package.timeScale), package.defaultNetType.name, package.defaultLifetime.name


def _compare_package(old: PackageSymbol, new: PackageSymbol, *, repairing: bool) -> str | None:
    if _package_settings(old) != _package_settings(new):
        changes = [
            f"{setting} from {before} to {after}"
            for setting, before, after in zip(
                ("timescale", "default_nettype", "lifetime"),
                _package_settings(old),
                _package_settings(new),
                strict=True,
            )
            if before != after
        ]
        return f"changed compiler settings for package {old.name} ({', '.join(changes)})"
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
            for definition in module_definitions(compilation)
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


def _syntax_by_file(compilation: Compilation) -> dict[Path, list[SyntaxNode]]:
    """Keep nodes alive only for the comparison of the two loaded syntax trees."""
    syntax: dict[Path, list[SyntaxNode]] = defaultdict(list)
    for tree in compilation.getSyntaxTrees():
        for node in syntax_members(tree):
            path, _ = _location(compilation.sourceManager, node.sourceRange.start)
            syntax[path].append(node)
    return syntax


def _same_syntax(before: list[SyntaxNode], after: list[SyntaxNode]) -> bool:
    return len(before) == len(after) and all(
        a.isEquivalentTo(b) for a, b in zip(before, after, strict=True)
    )


def order_warnings(original: CompiledInputs, result: CompiledInputs) -> Iterator[RtlDiagnostic]:
    """Describe observed side effects without changing the package order."""
    before, after = original.model, result.model
    before.getAllDiagnostics()
    after.getAllDiagnostics()
    repairing = before.hasIssuedErrors or after.hasIssuedErrors
    for reason in _package_changes(before, after, repairing=repairing):
        yield RtlDiagnostic("order_warnings", "PackageChange", f"Moving packages {reason}.")

    old = _syntax_by_file(before)
    new = _syntax_by_file(after)
    for path in sorted(old.keys() | new.keys()):
        if not _same_syntax(old.get(path, []), new.get(path, [])):
            component, origin = result.ownership.lookup(result.owners.get(path, path))
            yield RtlDiagnostic(
                "order_warnings",
                "ActiveSyntaxChanged",
                "Moving packages changes active syntax",
                file=str(path),
                component=component,
                origin=origin,
                rendered=f"Moving packages changes active syntax in {source_location(path)}.",
            )

    settings = directive_states(before)
    for key, state in directive_states(after).items():
        if key in settings and settings[key] != state:
            name, path = key
            component, origin = result.ownership.lookup(result.owners.get(path, path))
            yield RtlDiagnostic(
                "order_warnings",
                "CompilerSettingsChanged",
                f"Compiler settings changed for {name}",
                file=str(path),
                component=component,
                origin=origin,
                rendered=f"Compiler settings changed for {name} in {source_location(path)}.",
            )
