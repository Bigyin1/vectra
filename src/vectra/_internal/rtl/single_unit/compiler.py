"""Compile SystemVerilog inputs and collect PySlang diagnostics."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from shlex import join
from typing import TYPE_CHECKING

from ....api.config import SingleUnitOptions
from ....api.errors import InvalidPackage, SingleUnitCheckError
from ...log_sections import display_errors, section, source_location
from ..manifest import resolve_file
from ..run_report import decisions
from ..syntax import buffer_text
from . import debug
from .macros import MacroLocation, scan_macros

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from pyslang import Bag, BufferID, Diagnostic, SourceBuffer, SourceLocation, SourceManager
    from pyslang.ast import Compilation, PackageSymbol
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxNode, SyntaxTree

    from ....api.rtl import SourceList, _OmittedFileset
    from .macros import MacroInventory


log = logging.getLogger("vectra.api.single_unit")


def compile_sources(
    sources: SourceList,
    *,
    resolved_files: tuple[Path, ...] | None = None,
    includes: dict[BufferID, bool] | None = None,
) -> tuple[Driver, Compilation]:
    if not sources.files:
        raise InvalidPackage(
            f"No RTL inputs for target {sources.target!r}. A top requires HDL sources in add. "
            "Use vlibs only for instance lookup."
        )
    if resolved_files is None:
        resolved_files = tuple(path.resolve() for path in sources.files)
    driver = _parse_sources(_arguments(sources, resolved_files), includes)
    model = driver.createCompilation()
    if includes is None and log.isEnabledFor(logging.DEBUG):
        debug.diagnostics(driver, _error_diagnostics(model))
    return driver, model


def raw_errors(driver: Driver, compilation: Compilation) -> tuple[str, ...]:
    return tuple(sorted(_format_errors(driver, _error_diagnostics(compilation))))


def _parse_sources(arguments: list[str], includes: dict[BufferID, bool] | None) -> Driver:
    try:
        from pyslang import VersionInfo
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage(
            "Single-unit validation requires PySlang. Check your Vectra installation. "
            f"PySlang import failed: {error}"
        ) from error

    log.debug("Running PySlang %s with a fresh driver", VersionInfo.getVersionString())
    options = CommandLineOptions()
    options.expandEnvVars = False
    options.ignoreProgramName = True
    driver = Driver()
    driver.addStandardArgs()
    if not driver.parseCommandLine(join(arguments), options) or not driver.processOptions():
        raise InvalidPackage("PySlang could not configure single-unit compilation")

    manager = driver.sourceManager

    def entered(buffer: BufferID, returning: bool, skipped: bool) -> None:
        if includes is not None and not returning and manager.getIncludedFrom(buffer):
            includes[buffer] = not skipped

    if not driver.parseAllSources(entered if includes is not None else None):
        details = "\n".join(driver.sourceLoader.errors)
        raise InvalidPackage(f"PySlang could not load single-unit sources:\n{details}")
    return driver


def _arguments(sources: SourceList, resolved_files: tuple[Path, ...]) -> list[str]:
    arguments = ["--single-unit"]
    for top in sources.tops:
        arguments.extend(("--top", top))
    for define in sources.defines:
        arguments.extend(("-D", define))
    for directory in sources.incdirs:
        arguments.extend(("-I", str(directory.resolve())))
    for library in sources.vlibs:
        arguments.extend(("-y" if library.is_dir() else "-v", _driver_path(library.resolve())))
    arguments.extend(_driver_path(path) for path in resolved_files)
    return arguments


def _driver_path(path: Path) -> str:
    absolute = str(path)
    if "*" in absolute or "?" in absolute:
        # Slang treats literal wildcard characters in its file arguments as glob patterns.
        raise InvalidPackage(f"PySlang cannot pass this path literally: {absolute}")
    return absolute


def compilation_errors(
    driver: Driver, compilation: Compilation, sources: SourceList, *, report_omissions: bool = True
) -> tuple[str, ...]:
    errors = _error_diagnostics(compilation)
    missing = {name for item in errors if (name := _unknown_module(item)) is not None}
    if missing:
        blackboxes = set(sources.blackboxes)
        omitted = _omitted_modules(driver, sources, missing - blackboxes)
        allowed = blackboxes | omitted.keys()
        errors = [item for item in errors if _unknown_module(item) not in allowed]
        if report_omissions and (trace := decisions.get()):
            trace.suppressed.update(dict.fromkeys(sorted(missing & blackboxes), "blackbox"))
            trace.suppressed.update(
                {name: f"{item.component}/{item.name}" for name, item in sorted(omitted.items())}
            )
        if report_omissions and log.isEnabledFor(logging.DEBUG):
            debug.unknown_modules(missing, blackboxes, omitted, sources.target)
    if report_omissions:
        log.debug("Single-unit errors after omission filtering: %d", len(errors))
    return _format_errors(driver, errors)


def check_compilation(driver: Driver, compilation: Compilation, sources: SourceList) -> None:
    if errors := compilation_errors(driver, compilation, sources):
        raise SingleUnitCheckError(sources, errors)


def _error_diagnostics(compilation: Compilation) -> list[Diagnostic]:
    from pyslang import Diags

    return [
        item
        for item in compilation.getAllDiagnostics()
        if item.isError() or item.code == Diags.DuplicateDefinition
    ]


def _format_errors(driver: Driver, errors: list[Diagnostic]) -> tuple[str, ...]:
    from pyslang import DiagnosticEngine, DiagnosticSeverity, Diags, TextDiagnosticClient

    if not errors:
        return ()
    engine = DiagnosticEngine(driver.sourceManager)
    engine.setSeverity(Diags.DuplicateDefinition, DiagnosticSeverity.Error)
    client = TextDiagnosticClient()
    engine.addClient(client)
    messages = []
    for item in errors:
        engine.issue(item)
        messages.append(client.getString().rstrip())
        client.clear()
    return tuple(messages)


def _unknown_module(item: Diagnostic) -> str | None:
    from pyslang import Diags

    return str(item.args[0]) if item.code == Diags.UnknownModule and item.args else None


def _omitted_modules(
    driver: Driver, sources: SourceList, missing: set[str]
) -> dict[str, _OmittedFileset]:
    from pyslang import SourceManager

    if not missing or not sources._omitted_filesets:
        return {}

    manager = SourceManager()
    for directory in sources.incdirs:
        manager.addUserDirectories(str(directory.resolve()))
    options = driver.createOptionBag()
    libraries = set(sources.vlibs)
    seen = {*sources.files, *libraries, *sources.excluded_files}
    omitted: dict[str, _OmittedFileset] = {}
    for fileset in sources._omitted_filesets:
        pending = set(fileset.files) - seen
        candidates = (path for path in sorted(pending) if path.parent not in libraries)
        names = _declared_modules(candidates, manager, options)
        for name in sorted(missing.intersection(names)):
            omitted.setdefault(name, fileset)
        seen.update(pending)

    # An explicitly excluded definition stays an error even if an unselected
    # File Set supplies a separate definition of the same module.
    excluded = sources.excluded_files if omitted else ()
    for name in _declared_modules(excluded, manager, options):
        omitted.pop(name, None)
    return omitted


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
class CompiledInputs:
    driver: Driver
    model: Compilation
    owners: dict[Path, Path]
    buffers: list[BufferID]
    includes: dict[BufferID, bool]

    def header_paths(self, *, active_only: bool) -> Iterator[tuple[Path, Path]]:
        """Yield primary input and included path, optionally retaining guard skips."""
        manager = self.driver.sourceManager
        for buffer, entered in self.includes.items():
            if active_only and not entered:
                continue
            parent = manager.getIncludedFrom(buffer)
            if parent and (location := self.location(parent)) is not None:
                path = manager.getFullPath(buffer)
                yield location.owner, self.owners.get(path, path)

    def design_buffers(self) -> Iterator[tuple[BufferID, str]]:
        """Yield the original primary file texts already loaded by Slang."""
        from pyslang import BufferKind

        manager = self.driver.sourceManager
        for buffer in self.buffers:
            if manager.getBufferKind(buffer) == BufferKind.DesignFile:
                yield buffer, buffer_text(manager, buffer)

    def design_members(self, *, skip: set[BufferID]) -> Iterator[SyntaxNode]:
        """Skip only complete declarations in known plain files, never mixed spans."""
        for tree in self.model.getSyntaxTrees():
            if tree.isLibraryUnit:
                continue
            for member in syntax_members(tree):
                span = member.sourceRange
                if span.start.buffer != span.end.buffer or span.start.buffer not in skip:
                    yield member

    def macros(self, sources: SourceList) -> MacroInventory:
        """Only reopen inputs that could contain directives or macro expansions."""
        manager = self.driver.sourceManager
        plain = {
            self.owners.get(manager.getFullPath(buffer))
            for buffer, text in self.design_buffers()
            if "`" not in text
        }
        files = tuple(path for path in sources.files if path not in plain)
        return scan_macros(replace(sources, files=files))

    def location(self, location: SourceLocation) -> MacroLocation | None:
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
        return MacroLocation(
            owner_path,
            path,
            manager.getLineNumber(original),
            expansion=_macro_trace(manager, location),
        )


class OrderingTrials:
    """Share a retry limit and resolved input paths across one ordering run."""

    def __init__(self, options: SingleUnitOptions | None = None) -> None:
        self.options = options or SingleUnitOptions()
        self.limit = self.options.max_retries
        self.count = 0
        self._paths: dict[Path, Path] = {}

    def compile(
        self, sources: SourceList, previous: CompiledInputs | None = None
    ) -> CompiledInputs:
        directories: dict[Path, Path] = {}
        for path in sources.files:
            if path not in self._paths:
                _, self._paths[path] = resolve_file(path, directories)
        files = tuple(self._paths[path] for path in sources.files)
        owners = dict(zip(files, sources.files, strict=True))
        # Library lookup depends on the new parse. Keep it under Slang's driver.
        reuse = previous is not None and not sources.vlibs and bool(files)
        with section(
            log,
            "Order attempt %d: files=%d reuse buffers=%s vlibs=%d",
            self.count,
            len(files),
            reuse,
            len(sources.vlibs),
        ):
            if previous is not None and reuse:
                compiled = _reparse(previous, files, owners)
            else:
                includes: dict[BufferID, bool] = {}
                driver, model = compile_sources(sources, resolved_files=files, includes=includes)
                compiled = CompiledInputs(
                    driver, model, owners, driver.sourceManager.getAllBuffers(), includes
                )
            if log.isEnabledFor(logging.DEBUG):
                debug.diagnostics(compiled.driver, _error_diagnostics(compiled.model))
                debug.includes(compiled)
        return compiled

    def retry(self, sources: SourceList, previous: CompiledInputs, action: str) -> CompiledInputs:
        if self.count >= self.limit:
            diagnostics = compilation_errors(
                previous.driver, previous.model, sources, report_omissions=False
            )
            message = (
                f"Single-unit ordering reached the limit of {self.count} trials after the "
                f"initial compilation. Another trial is needed for {action}. "
                "List the required headers and file order explicitly in sources.yaml."
            )
            raise InvalidPackage(f"{message}\n{display_errors(diagnostics)}".rstrip())
        self.count += 1
        if trace := decisions.get():
            trace.retries.append(action)
        log.debug("Single-unit trial %d/%d: %s", self.count, self.limit, action)
        return self.compile(sources, previous)


def _trial_buffers(previous: CompiledInputs, files: tuple[Path, ...]) -> list[SourceBuffer]:
    manager = previous.driver.sourceManager
    # Paths already loaded are canonical cache keys. Only skip canonicalization
    # for these lookups, never for new headers or for relative includes.
    manager.setDisableProximatePaths(previous.owners.keys() >= set(files))
    try:
        return [manager.readSource(str(path)) for path in files]
    except OSError as error:
        raise InvalidPackage(f"Cannot read single-unit source: {error}") from error
    finally:
        manager.setDisableProximatePaths(False)


def _reparse(
    previous: CompiledInputs, files: tuple[Path, ...], owners: dict[Path, Path]
) -> CompiledInputs:
    """Reuse Slang's file contents but give each trial new locations and macro state."""
    from pyslang import BufferKind
    from pyslang.ast import Compilation
    from pyslang.syntax import SyntaxTree

    driver = previous.driver
    manager = driver.sourceManager
    start = len(manager.getAllBuffers())
    inputs = _trial_buffers(previous, files)
    options = driver.createOptionBag()
    tree = SyntaxTree.fromBuffers(inputs, manager, options)
    model = Compilation(options)
    model.addSyntaxTree(tree)
    buffers = manager.getAllBuffers()[start:]
    # fromBuffers has no callback. A guard skip creates a buffer but leaves
    # the include directive's source buffer empty.
    active = {item.buffer.id for item in tree.getIncludeDirectives()}
    includes = {
        buf: buf in active
        for buf in buffers
        if manager.getBufferKind(buf) == BufferKind.IncludeFile
    }
    return CompiledInputs(driver, model, owners, buffers, includes)
