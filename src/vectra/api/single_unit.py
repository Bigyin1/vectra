"""Check an ordered SystemVerilog source list with PySlang."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from shlex import join
from typing import TYPE_CHECKING

from .errors import InvalidPackage

if TYPE_CHECKING:
    from pathlib import Path

    from pyslang import Diagnostic, SourceManager
    from pyslang.ast import Compilation
    from pyslang.driver import Driver
    from pyslang.syntax import SyntaxNode, SyntaxTree

    from .._internal.rtl.single_unit_snapshot import SingleUnitSnapshot
    from .rtl import SourceList


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SingleUnitReport:
    """Compiler errors and inputs that appear unused for the requested tops."""

    diagnostics: tuple[str, ...] = ()
    unused_files: tuple[Path, ...] = ()
    unused_vlibs: tuple[Path, ...] = ()


def validate_single_unit(sources: SourceList) -> SingleUnitReport:
    """Compile the supplied files in source-list order and report unused candidates.

    Only unknown-module diagnostics with an intentionally omitted definition are
    filtered. Other errors, including errors in packages or headers, are reported.
    """
    driver, compilation = _compile(sources)
    errors = _compilation_errors(driver, compilation, sources)
    if errors:
        return SingleUnitReport(diagnostics=errors)
    return _unused_inputs(sources, *_unused_paths(driver, compilation))


def order_single_unit(sources: SourceList) -> SourceList:
    """Resolve a single-unit order from proven dependencies and authored intent.

    Use textual inclusion for redundant headers discovered by a manifest glob.
    Raise InvalidPackage when a compilation or its order cannot be resolved.
    """
    try:
        from .._internal.rtl.single_unit_order import order_inputs
    except ModuleNotFoundError as error:
        if error.name != "networkx":
            raise
        raise InvalidPackage(
            "Single-unit ordering requires NetworkX. Install with pip install 'vectra[slang]'."
        ) from error

    return order_inputs(sources)


def narrow_single_unit(sources: SourceList) -> SourceList:
    """Remove unused module files and libraries for the selected tops and defines.

    Recompile one batch of suspected unused inputs. If the trial changes the
    active design, log a warning and return the original list. Raise
    InvalidPackage if the original list fails validation.
    """
    driver, compilation = _compile(sources)
    errors = _compilation_errors(driver, compilation, sources)
    if errors:
        diagnostics = "\n".join(errors)
        raise InvalidPackage(f"Single-unit compilation failed\n{diagnostics}")
    loaded, unused = _unused_paths(driver, compilation)
    report = _unused_inputs(sources, loaded, unused)
    if not (report.unused_files or report.unused_vlibs):
        return sources

    reduced = _without_unused(sources, report)
    if reason := _check_reduction(driver, compilation, reduced, unused):
        log.warning(
            "Kept the original single-unit source list because the trial %s "
            "(source files=%d, Verilog libraries=%d)",
            reason,
            len(report.unused_files),
            len(report.unused_vlibs),
        )
        return sources
    return reduced


def _without_unused(sources: SourceList, report: SingleUnitReport) -> SourceList:
    unused_files = set(report.unused_files)
    unused_vlibs = set(report.unused_vlibs)
    return replace(
        sources,
        files=tuple(path for path in sources.files if path not in unused_files),
        package_files=tuple(path for path in sources.package_files if path not in unused_files),
        vlibs=tuple(path for path in sources.vlibs if path not in unused_vlibs),
    )


def _check_reduction(
    driver: Driver, compilation: Compilation, reduced: SourceList, unused: set[Path]
) -> str | None:
    from .._internal.rtl.single_unit_snapshot import capture_single_unit

    try:
        trial_driver, trial_compilation = _compile(reduced)
    except InvalidPackage as error:
        return f"prevented recompilation: {error}"
    if _raw_errors(trial_driver, trial_compilation) != _raw_errors(driver, compilation):
        return "changed PySlang errors"
    before = capture_single_unit(driver, compilation)
    after = capture_single_unit(trial_driver, trial_compilation)
    return _input_change(before, after, unused)


def _input_change(
    before: SingleUnitSnapshot, after: SingleUnitSnapshot, unused: set[Path]
) -> str | None:
    if (after.definitions, after.exports) != (before.definitions, before.exports):
        return "changed elaborated definitions or DPI exports"
    if after.loaded - before.loaded:
        return "loaded different source or library files"
    lost = before.loaded - after.loaded
    if uncertain := lost - unused:
        return f"dropped an input whose role could not be determined ({min(uncertain)})"
    expected = tuple(item for item in before.members if item[0] not in lost)
    if after.members != expected:
        return "changed the active preprocessed syntax"
    return None


def _compile(sources: SourceList) -> tuple[Driver, Compilation]:
    if not sources.tops:
        raise InvalidPackage(
            "Single-unit validation requires at least one top. Select a top first."
        )
    if not sources.files and not sources.vlibs:
        raise InvalidPackage("Single-unit validation requires HDL sources or Verilog libraries.")
    driver = _parse_sources(sources)
    return driver, driver.createCompilation()


def _raw_errors(driver: Driver, compilation: Compilation) -> tuple[str, ...]:
    return tuple(sorted(_format_errors(driver, _error_diagnostics(compilation))))


def _parse_sources(sources: SourceList) -> Driver:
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
    if (
        not driver.parseCommandLine(join(_arguments(sources)), options)
        or not driver.processOptions()
    ):
        raise InvalidPackage("PySlang could not configure single-unit compilation")
    if not driver.parseAllSources():
        details = "\n".join(driver.sourceLoader.errors)
        raise InvalidPackage(f"PySlang could not load single-unit sources:\n{details}")
    return driver


def _arguments(sources: SourceList) -> list[str]:
    arguments = ["--single-unit"]
    for top in sources.tops:
        arguments.extend(("--top", top))
    for define in sources.defines:
        arguments.extend(("-D", define))
    for directory in sources.incdirs:
        arguments.extend(("-I", str(directory.resolve())))
    for library in sources.vlibs:
        arguments.extend(("-y" if library.is_dir() else "-v", _driver_path(library)))
    arguments.extend(_driver_path(path) for path in sources.files)
    return arguments


def _driver_path(path: Path) -> str:
    absolute = str(path.resolve())
    if "*" in absolute or "?" in absolute:
        # Slang treats literal wildcard characters in its file arguments as glob patterns.
        raise InvalidPackage(f"PySlang cannot pass this path literally: {absolute}")
    return absolute


def _compilation_errors(
    driver: Driver, compilation: Compilation, sources: SourceList
) -> tuple[str, ...]:
    from pyslang import Diags

    errors = _error_diagnostics(compilation)
    if any(item.code == Diags.UnknownModule for item in errors):
        omitted = {*sources.blackboxes, *_excluded_modules(driver, sources)}
        errors = [item for item in errors if not _is_omitted_module(item, omitted)]
    return _format_errors(driver, errors)


def _error_diagnostics(compilation: Compilation) -> list[Diagnostic]:
    return [item for item in compilation.getAllDiagnostics() if item.isError()]


def _format_errors(driver: Driver, errors: list[Diagnostic]) -> tuple[str, ...]:
    from pyslang import DiagnosticEngine

    return tuple(
        DiagnosticEngine.reportAll(driver.sourceManager, [item]).rstrip() for item in errors
    )


def _is_omitted_module(item: Diagnostic, names: set[str]) -> bool:
    from pyslang import Diags

    return item.code == Diags.UnknownModule and bool(item.args) and item.args[0] in names


def _excluded_modules(driver: Driver, sources: SourceList) -> set[str]:
    from pyslang import SourceManager
    from pyslang.syntax import ModuleDeclarationSyntax, SyntaxKind, SyntaxTree

    manager = SourceManager()
    for directory in sources.incdirs:
        manager.addUserDirectories(str(directory.resolve()))
    options = driver.createOptionBag()
    names = set()
    for path in sources.excluded_files:
        if path.suffix.casefold() not in {".v", ".sv", ".vh", ".svh"} or not path.is_file():
            continue
        tree = SyntaxTree.fromFile(str(path), manager, options)
        for node in _members(tree):
            if (
                isinstance(node, ModuleDeclarationSyntax)
                and node.kind == SyntaxKind.ModuleDeclaration
            ):
                names.add(node.header.name.valueText)
    return names


def _members(tree: SyntaxTree) -> tuple[SyntaxNode, ...]:
    from pyslang.syntax import CompilationUnitSyntax

    root = tree.root
    return tuple(root.members) if isinstance(root, CompilationUnitSyntax) else (root,)


def _module_only_files(driver: Driver) -> set[Path]:
    from pyslang.syntax import SyntaxKind

    modules: set[Path] = set()
    other: set[Path] = set()
    manager: SourceManager = driver.sourceManager
    for tree in driver.syntaxTrees:
        for node in _members(tree):
            path = manager.getFullPath(node.sourceRange.start.buffer)
            if node.kind == SyntaxKind.ModuleDeclaration:
                modules.add(path)
            else:
                other.add(path)
    return modules - other


def _loaded_files(manager: SourceManager) -> tuple[set[Path], set[Path]]:
    from pyslang import BufferKind

    paths: set[Path] = set()
    keep: set[Path] = set()
    for buffer in manager.getAllBuffers():
        kind = manager.getBufferKind(buffer)
        if kind not in {BufferKind.DesignFile, BufferKind.LibraryFile, BufferKind.IncludeFile}:
            continue
        path = manager.getFullPath(buffer)
        paths.add(path)
        # Directives (including macros) and includes may be used outside the file's modules.
        if kind == BufferKind.IncludeFile or "`" in manager.getSourceText(buffer):
            keep.add(path)
    return paths, keep


def _unused_paths(driver: Driver, compilation: Compilation) -> tuple[set[Path], set[Path]]:
    manager: SourceManager = driver.sourceManager
    loaded, keep = _loaded_files(manager)
    keep.update(
        manager.getFullPath(definition.location.buffer)
        for definition in compilation.getDefinitions()
        if definition.instanceCount > 0
    )
    return loaded, _module_only_files(driver) - keep


def _unused_inputs(
    sources: SourceList, loaded: set[Path], candidates: set[Path]
) -> SingleUnitReport:
    return SingleUnitReport(
        unused_files=tuple(path for path in sources.files if path.resolve() in candidates),
        unused_vlibs=tuple(
            path for path in sources.vlibs if _unused_library(path.resolve(), loaded, candidates)
        ),
    )


def _unused_library(path: Path, loaded: set[Path], candidates: set[Path]) -> bool:
    if path.is_dir():
        return not any(file not in candidates and file.is_relative_to(path) for file in loaded)
    return path in candidates
