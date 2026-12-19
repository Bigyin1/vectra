"""Configure PySlang and reuse loaded inputs after package moves."""

from __future__ import annotations

import logging
from pathlib import Path
from shlex import join
from typing import TYPE_CHECKING

from vectra.api.diagnostics import section
from vectra.api.errors import InvalidPackage

from . import debug
from .compilation import CompiledInputs
from .parse_limit import check_parse_limit

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pyslang import BufferID, SourceBuffer
    from pyslang.driver import Driver

    from ..model import SourceList


log = logging.getLogger("vectra.api.slang")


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


def _resolve_files(files: tuple[Path, ...]) -> tuple[Path, ...]:
    """Resolve each ordinary file's parent only once per compilation."""
    directories = {parent: parent.resolve() for parent in {path.parent for path in files}}
    return tuple(
        path.resolve() if path.is_symlink() else directories[path.parent] / path.name
        for path in files
    )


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
