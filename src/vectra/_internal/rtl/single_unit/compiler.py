"""Compile SystemVerilog inputs and collect PySlang diagnostics."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from shlex import join
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ...log_sections import section, source_location
from . import debug
from .diagnostics import Ownership
from .parse_limit import check_parse_limit

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from pyslang import (
        Bag,
        BufferID,
        Diagnostic,
        Diagnostics,
        SourceBuffer,
        SourceLocation,
        SourceManager,
    )
    from pyslang.ast import Compilation, DefinitionSymbol, PackageSymbol
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxNode, SyntaxTree

    from ..model import OmittedFileset, SourceList


log = logging.getLogger("vectra.api.single_unit")


def _parse_sources(arguments: list[str]) -> Driver:
    try:
        from pyslang import VersionInfo
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage(
            "RTL validation requires PySlang. Check your Vectra installation. "
            f"PySlang import failed: {error}"
        ) from error

    log.debug("Running PySlang %s with a fresh driver", VersionInfo.getVersionString())
    options = CommandLineOptions()
    options.expandEnvVars = False
    options.ignoreProgramName = True
    driver = Driver()
    driver.addStandardArgs()
    if not driver.parseCommandLine(join(arguments), options) or not driver.processOptions():
        raise InvalidPackage("PySlang could not configure RTL compilation")

    # Vectra renders selected diagnostics itself, using this driver's severity settings.
    driver.diagEngine.clearClients()
    driver.diagEngine.setErrorLimit(0)
    _load_inputs(driver)
    return driver


def _load_inputs(driver: Driver) -> None:
    manager = driver.sourceManager
    includes: dict[BufferID, bool] = {}
    trace = log.isEnabledFor(logging.DEBUG)

    def entered(buffer: BufferID, returning: bool, skipped: bool) -> None:
        if not returning and manager.getIncludedFrom(buffer):
            includes[buffer] = not skipped

    if not driver.parseAllSources(entered if trace else None):
        details = "\n".join(driver.sourceLoader.errors)
        raise InvalidPackage(f"PySlang could not load RTL sources:\n{details}")
    if trace:
        debug.includes(manager, includes)


def _arguments(sources: SourceList, resolved_files: tuple[Path, ...]) -> list[str]:
    arguments = ["--single-unit"] if sources.single_unit else []
    arguments.extend(sources.slang._compiler_args())
    arguments.extend(_include_arguments(sources))
    for top in sources.tops:
        arguments.extend(("--top", top))
    for define in sources.defines:
        arguments.extend(("-D", define))
    for library in sources._analysis_vlibs:
        arguments.extend(("-y" if library.is_dir() else "-v", _driver_path(library.resolve())))
    arguments.extend(_driver_path(path) for path in resolved_files)
    return arguments


def _include_arguments(sources: SourceList) -> Iterator[str]:
    if sources.tool_cwd is not None:
        yield from ("--disable-local-includes", "-I", str(sources.tool_cwd))
    for directory in sources._resolved_incdirs:
        yield from ("-I", str(directory))


def _driver_path(path: Path) -> str:
    absolute = str(path)
    if "*" in absolute or "?" in absolute:
        # Slang treats literal wildcard characters in its file arguments as glob patterns.
        raise InvalidPackage(f"PySlang cannot pass this path literally: {absolute}")
    return absolute


def compilation_errors(compiled: CompiledInputs) -> list[Diagnostic]:
    sources = compiled.sources
    errors, _ = compiled.diagnostics
    preview = not sources.slang.local_only and log.isEnabledFor(logging.DEBUG)
    if preview:
        debug.diagnostics(compiled.driver, errors)
    missing = compiled.missing
    if missing:
        blackboxes = compiled.blackboxed
        omitted = compiled.omitted
        allowed = blackboxes | omitted.keys()
        errors = [item for item in errors if _unknown_module(item) not in allowed]
        if preview:
            debug.unknown_modules(missing, blackboxes, omitted, sources.target)
    log.debug("Single-unit errors after omission filtering: %d", len(errors))
    return errors


def format_diagnostics(
    driver: Driver, errors: list[Diagnostic], *, hints: dict[SourceLocation, str] | None = None
) -> list[tuple[Diagnostic, str]]:
    from pyslang import TextDiagnosticClient

    if not errors:
        return []
    engine = driver.diagEngine
    client = TextDiagnosticClient()
    engine.addClient(client)
    messages = []
    for item in errors:
        engine.issue(item)
        if message := client.getString().rstrip():
            if hints and item.location in hints:
                message += "\n" + hints[item.location]
            messages.append((item, message))
        client.clear()
    engine.clearClients()
    return messages


def _unknown_module(item: Diagnostic) -> str | None:
    from pyslang import Diags

    return str(item.args[0]) if item.code == Diags.UnknownModule and item.args else None


def include_root(manager: SourceManager, buffer: BufferID, name: Path) -> Path | None:
    path: Path = manager.getFullPath(buffer)
    # Symlinks and parent traversals can hide the actual lookup directory.
    size = len(name.parts)
    return path.parents[size - 1] if path.parts[-size:] == name.parts else None


def _omission_manager(driver: Driver, sources: SourceList) -> SourceManager:
    """Parse unselected models with the same header search order as selected files."""
    from pyslang import SourceManager

    manager = SourceManager()
    manager.setIncDirFirst(driver.sourceManager.getIncDirFirst())
    if sources.tool_cwd is not None:
        manager.setDisableLocalIncludes(True)
        manager.addUserDirectories(str(sources.tool_cwd))
    for directory in sources._resolved_incdirs:
        manager.addUserDirectories(str(directory))
    return manager


def _omitted_inputs(
    driver: Driver, sources: SourceList, missing: set[str]
) -> dict[str, OmittedFileset]:
    if not missing or not sources._layout.omitted_filesets:
        return {}

    manager = _omission_manager(driver, sources)
    options = driver.createOptionBag()
    result = _find_omissions(sources, missing, manager, options)
    # Explicit exclusions always take precedence, even over another definition.
    if result:
        excluded = (p for p in sources.excluded_files if sources._can_inspect_omission(p))
        for name in _declared_modules(excluded, manager, options):
            result.pop(name, None)
            if not result:
                break
    return result


def _find_omissions(
    sources: SourceList, missing: set[str], manager: SourceManager, options: Bag
) -> dict[str, OmittedFileset]:
    result: dict[str, OmittedFileset] = {}
    libraries = set(sources.vlibs)
    seen = {*sources.files, *libraries, *sources.excluded_files}
    for fileset in sources._layout.omitted_filesets:
        pending = set(fileset.files) - seen
        candidates = (
            path
            for path in sorted(pending)
            if path.parent not in libraries and sources._can_inspect_omission(path)
        )
        for name in _declared_modules(candidates, manager, options):
            if name in missing:
                result.setdefault(name, fileset)
            if len(result) == len(missing):
                return result
        seen.update(pending)
    return result


def _declared_modules(paths: Iterable[Path], manager: SourceManager, options: Bag) -> Iterator[str]:
    from pyslang.syntax import ModuleDeclarationSyntax, SyntaxKind, SyntaxTree

    for path in paths:
        if path.suffix.casefold() not in {".v", ".sv", ".vh", ".svh"} or not path.is_file():
            continue
        tree = SyntaxTree.fromFile(str(path), manager, options)
        for node in syntax_members(tree):
            if (
                isinstance(node, ModuleDeclarationSyntax)
                and node.kind == SyntaxKind.ModuleDeclaration
            ):
                yield node.header.name.valueText


def module_definitions(model: Compilation) -> Iterator[DefinitionSymbol]:
    """Slang also returns UDPs, which have no instance count or module settings."""
    from pyslang.ast import DefinitionSymbol

    for symbol in model.getDefinitions():
        if isinstance(symbol, DefinitionSymbol):
            yield symbol


def user_packages(model: Compilation) -> dict[str, PackageSymbol]:
    """Index the design's packages once, excluding Slang's built-in std package."""
    standard = model.getStdPackage()
    return {package.name: package for package in model.getPackages() if package is not standard}


def syntax_members(tree: SyntaxTree) -> tuple[SyntaxNode, ...]:
    from pyslang.syntax import CompilationUnitSyntax

    root = tree.root
    return tuple(root.members) if isinstance(root, CompilationUnitSyntax) else (root,)


def _macro_trace(manager: SourceManager, location: SourceLocation) -> tuple[str, ...]:
    """Follow nested calls back to the argument or invocation written by the engineer."""
    frames = []
    while manager.isMacroLoc(location):
        name = manager.getMacroName(location)
        body = manager.getExpansionLoc(location) if manager.isMacroArgLoc(location) else location
        origin = manager.getFullyOriginalLoc(body)
        path = manager.getFullPath(origin.buffer)
        if name:
            frame = f"`{name}"
            if path.is_absolute():
                frame += f" at {source_location(path, manager.getLineNumber(origin))}"
            frames.append(frame)
        location = manager.getMacroCallerLoc(location)
    return tuple(reversed(frames))


@dataclass(frozen=True)
class InputLocation:
    """A source location and the primary input responsible for it."""

    owner: Path
    path: Path
    line: int
    expansion: tuple[str, ...] = ()

    def describe(self) -> str:
        position = source_location(self.path, self.line)
        if self.expansion:
            return f"{position} (expanded through {' -> '.join(self.expansion)})"
        return position

    def move_before(self, used: InputLocation, what: str) -> str:
        """Suggest a local edit or an ordering change to the primary inputs."""
        if self.owner == used.owner:
            return (
                f"Move the {what} or its include before the use in {source_location(used.owner)}."
            )
        return (
            f"In sources.yaml, place {source_location(self.owner)} "
            f"before {source_location(used.owner)} using an earlier File Set."
        )


@dataclass(frozen=True)
class CompiledInputs:
    driver: Driver
    model: Compilation
    owners: dict[Path, Path]
    buffers: list[BufferID]
    sources: SourceList

    @cached_property
    def ownership(self) -> Ownership:
        return Ownership(self.sources)

    @cached_property
    def resolved_files(self) -> dict[Path, Path]:
        """Retain the original paths even when multiple symlinks share an owner."""
        known = {path: real for real, path in self.owners.items()}
        return {path: known.get(path) or path.resolve() for path in self.sources._analysis_files}

    def top_declarations(self, requested: set[str]) -> dict[str, set[Path]]:
        """Index active module and program names by the input that introduced them."""
        from pyslang.syntax import ModuleDeclarationSyntax, SyntaxKind

        result: dict[str, set[Path]] = {}
        for tree in self.model.getSyntaxTrees():
            if tree.isLibraryUnit:
                continue
            for node in syntax_members(tree):
                if not isinstance(node, ModuleDeclarationSyntax) or node.kind not in (
                    SyntaxKind.ModuleDeclaration,
                    SyntaxKind.ProgramDeclaration,
                ):
                    continue
                token = node.header.name
                if token.valueText in requested and (location := self.location(token.location)):
                    result.setdefault(token.valueText, set()).add(location.owner)
        return result

    def split_diagnostics(self, items: Diagnostics) -> tuple[list[Diagnostic], list[Diagnostic]]:
        """Use the driver's effective severity, including compatibility overrides."""
        from pyslang import DiagnosticSeverity

        engine = self.driver.diagEngine
        errors, warnings = [], []
        for item in items:
            severity = engine.getSeverity(item.code, item.location)
            if severity in (DiagnosticSeverity.Error, DiagnosticSeverity.Fatal):
                errors.append(item)
            elif severity == DiagnosticSeverity.Warning and self.sources.slang.warnings:
                warnings.append(item)
        return errors, warnings

    @cached_property
    def diagnostics(self) -> tuple[list[Diagnostic], list[Diagnostic]]:
        items = self.model.getAllDiagnostics()
        if items and not self.sources.slang.warnings and not self.model.hasIssuedErrors:
            # Skip a potentially large batch of suppressed warnings in C++.
            engine = self.driver.diagEngine
            engine.clearCounts()
            engine.issue(items)
            if not engine.numErrors:
                return [], []
        return self.split_diagnostics(items)

    @cached_property
    def missing(self) -> set[str]:
        errors, _ = self.diagnostics
        return {name for item in errors if (name := _unknown_module(item)) is not None}

    @cached_property
    def blackboxed(self) -> set[str]:
        return self.sources._matched_blackboxes(self.missing)

    @cached_property
    def omitted(self) -> dict[str, OmittedFileset]:
        return _omitted_inputs(self.driver, self.sources, self.missing - self.blackboxed)

    def location(self, location: SourceLocation) -> InputLocation | None:
        if not location:
            return None
        manager: SourceManager = self.driver.sourceManager
        original = manager.getFileLoc(location)
        path = manager.getFullPath(original.buffer)
        owner = original
        while included := manager.getIncludedFrom(owner.buffer):
            owner = manager.getFileLoc(included)
        owner_path = self.owners.get(
            path if owner == original else manager.getFullPath(owner.buffer)
        )
        if owner_path is None:
            return None
        return InputLocation(
            owner_path,
            path,
            manager.getLineNumber(original),
            expansion=_macro_trace(manager, location),
        )


def _resolve_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    """Resolve each ordinary file's parent only once per compilation."""
    directories = {parent: parent.resolve() for parent in {path.parent for path in files}}
    return tuple(
        path.resolve() if path.is_symlink() else directories[path.parent] / path.name
        for path in files
    )


def require_top(sources: SourceList) -> None:
    """Prevent Slang from selecting all uninstantiated modules as implicit roots."""
    if not sources.tops:
        raise InvalidPackage(
            f"RTL validation requires a top for target {sources.target!r}. "
            "Pass TOP to slang or set tops for this target in sources.yaml."
        )


def has_inputs(sources: SourceList) -> bool:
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


def _fixed_libraries(previous: CompiledInputs) -> bool:
    """Repeat Slang lookup for -y directories and files shared by add and -v."""
    libraries = previous.sources._analysis_vlibs
    if not libraries:
        return True
    if any(path.is_dir() for path in libraries):
        return False
    units = sum(1 for tree in previous.model.getSyntaxTrees() if tree.isLibraryUnit)
    return units == len(libraries)


def compile_sources(sources: SourceList, previous: CompiledInputs | None = None) -> CompiledInputs:
    """Compile a list or recheck the same inputs after a package move."""
    reuse = previous is not None and sources.single_unit and _fixed_libraries(previous)
    with section(
        log,
        "Compile inputs: files=%d reuse buffers=%s vlibs=%d",
        len(sources._analysis_files),
        reuse,
        len(sources._analysis_vlibs),
    ):
        if reuse and previous is not None:
            compiled = _reparse(previous, sources)
        else:
            files = _resolve_files(sources._analysis_files)
            owners = dict(zip(files, sources._analysis_files, strict=True))
            driver = _parse_sources(_arguments(sources, files))
            check_parse_limit(driver.syntaxTrees, driver.sourceManager, sources)
            compiled = CompiledInputs(
                driver,
                driver.createCompilation(),
                owners,
                driver.sourceManager.getAllBuffers(),
                sources,
            )
        if not sources.slang.local_only and log.isEnabledFor(logging.DEBUG):
            errors, _ = compiled.split_diagnostics(compiled.model.getParseDiagnostics())
            if errors:
                debug.diagnostics(compiled.driver, errors)
    return compiled


def _cached_buffers(previous: CompiledInputs, files: tuple[Path, ...]) -> list[SourceBuffer]:
    resolved = previous.resolved_files
    manager = previous.driver.sourceManager
    # Paths already loaded are canonical cache keys. Only skip canonicalization
    # for these lookups, never for new headers or for relative includes.
    manager.setDisableProximatePaths(True)
    try:
        return [
            manager.readSource(str(resolved[path] if path in resolved else path.resolve()))
            for path in files
        ]
    except OSError as error:
        raise InvalidPackage(f"Cannot read single-unit source: {error}") from error
    finally:
        manager.setDisableProximatePaths(False)


def _library_buffers(previous: CompiledInputs) -> Iterator[BufferID]:
    """Retain include events rooted in the reused -v units only."""
    from pyslang import BufferKind

    manager = previous.driver.sourceManager
    for buffer in previous.buffers:
        root = buffer
        while site := manager.getIncludedFrom(root):
            root = manager.getFileLoc(site).buffer
        if manager.getBufferKind(root) == BufferKind.LibraryFile:
            yield buffer


def _reparse(previous: CompiledInputs, sources: SourceList) -> CompiledInputs:
    """Reuse Slang's file contents but give the new order fresh locations and macro state."""
    from pyslang.ast import Compilation
    from pyslang.syntax import SyntaxTree

    libraries = [item for item in previous.model.getSyntaxTrees() if item.isLibraryUnit]
    driver = previous.driver
    manager = driver.sourceManager
    start = len(manager.getAllBuffers())
    inputs = _cached_buffers(previous, sources._analysis_files)
    options = driver.createOptionBag()
    tree = SyntaxTree.fromBuffers(inputs, manager, options)
    # Explicit -v files are separate units with independent preprocessor state.
    check_parse_limit((*libraries, tree), manager, sources)
    model = Compilation(options)
    for library in libraries:
        model.addSyntaxTree(library)
    model.addSyntaxTree(tree)
    buffers = list(_library_buffers(previous)) if libraries else []
    buffers.extend(manager.getAllBuffers()[start:])
    return CompiledInputs(driver, model, previous.owners, buffers, sources)
