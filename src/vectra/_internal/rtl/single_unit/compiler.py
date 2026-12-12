"""Compile SystemVerilog inputs and collect PySlang diagnostics."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from shlex import join
from typing import TYPE_CHECKING

from ....api.errors import InvalidPackage
from ..manifest import resolve_file
from .macros import MacroLocation, scan_macros

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from pyslang import Bag, BufferID, Diagnostic, SourceLocation, SourceManager
    from pyslang.ast import Compilation
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxNode, SyntaxTree

    from ....api.rtl import SourceList, _OmittedFileset
    from .macros import MacroInventory


log = logging.getLogger("vectra.api.single_unit")


def compile_sources(
    sources: SourceList, *, resolved_files: tuple[Path, ...] | None = None
) -> tuple[Driver, Compilation]:
    if not sources.tops:
        raise InvalidPackage(
            "Single-unit validation requires at least one top. Select a top first."
        )
    if not sources.files and not sources.vlibs:
        raise InvalidPackage("Single-unit validation requires HDL sources or Verilog libraries.")
    if resolved_files is None:
        resolved_files = tuple(path.resolve() for path in sources.files)
    driver = _parse_sources(_arguments(sources, resolved_files))
    return driver, driver.createCompilation()


def raw_errors(driver: Driver, compilation: Compilation) -> tuple[str, ...]:
    return tuple(sorted(_format_errors(driver, _error_diagnostics(compilation))))


def _parse_sources(arguments: list[str]) -> Driver:
    try:
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage(
            "Single-unit validation requires PySlang. Install with pip install 'vectra[slang]'. "
            f"PySlang import failed: {error}"
        ) from error

    options = CommandLineOptions()
    options.expandEnvVars = False
    options.ignoreProgramName = True
    driver = Driver()
    driver.addStandardArgs()
    if not driver.parseCommandLine(join(arguments), options) or not driver.processOptions():
        raise InvalidPackage("PySlang could not configure single-unit compilation")
    if not driver.parseAllSources():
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
        if report_omissions:
            for name, fileset in omitted.items():
                log.debug(
                    "Module %r is unavailable from unselected File Set %r in %s (target %s)",
                    name,
                    fileset.name,
                    fileset.component,
                    sources.target,
                )
        allowed = blackboxes | omitted.keys()
        errors = [item for item in errors if _unknown_module(item) not in allowed]
    return _format_errors(driver, errors)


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


def syntax_members(tree: SyntaxTree) -> tuple[SyntaxNode, ...]:
    from pyslang.syntax import CompilationUnitSyntax

    root = tree.root
    return tuple(root.members) if isinstance(root, CompilationUnitSyntax) else (root,)


@dataclass(frozen=True)
class CompiledInputs:
    driver: Driver
    model: Compilation
    owners: dict[Path, Path]

    def design_buffers(self) -> Iterator[tuple[BufferID, str]]:
        """Yield the original primary file texts already loaded by Slang."""
        from pyslang import BufferKind

        manager = self.driver.sourceManager
        for buffer in manager.getAllBuffers():
            if manager.getBufferKind(buffer) == BufferKind.DesignFile:
                yield buffer, manager.getSourceText(buffer)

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
        original = manager.getFullyExpandedLoc(location)
        path = manager.getFullPath(original.buffer)
        owner = original
        while included := manager.getIncludedFrom(owner.buffer):
            owner = included
        owner_path = self.owners.get(
            path if owner == original else manager.getFullPath(owner.buffer)
        )
        if owner_path is None:
            return None
        return MacroLocation(owner_path, path, manager.getLineNumber(original))


class OrderingTrials:
    """Share a retry limit and resolved input paths across one ordering run."""

    limit = 4

    def __init__(self) -> None:
        self.count = 0
        self._paths: dict[Path, Path] = {}

    def compile(self, sources: SourceList) -> CompiledInputs:
        directories: dict[Path, Path] = {}
        for path in sources.files:
            if path not in self._paths:
                _, self._paths[path] = resolve_file(path, directories)
        files = tuple(self._paths[path] for path in sources.files)
        driver, model = compile_sources(sources, resolved_files=files)
        return CompiledInputs(driver, model, dict(zip(files, sources.files, strict=True)))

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
            raise InvalidPackage("\n".join((message, *diagnostics)))
        self.count += 1
        log.debug("Single-unit trial %d/%d: %s", self.count, self.limit, action)
        return self.compile(sources)
