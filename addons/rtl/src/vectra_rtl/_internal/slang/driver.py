"""Configure PySlang for the explicit CLI check."""

from __future__ import annotations

import logging
from pathlib import Path
from shlex import join
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage

from . import debug
from .compilation import CompiledInputs
from .parse_limit import check_parse_limit

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pyslang import BufferID
    from pyslang.driver import Driver

    from ..model import SourceList
    from .options import SlangOptions


log = logging.getLogger("vectra.api.slang")


def _parse_sources(arguments: list[str]) -> Driver:
    try:
        from pyslang import VersionInfo
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage(
            "RTL validation requires PySlang. Install vectra-rtl[slang]. "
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


def _arguments(
    sources: SourceList, resolved_files: tuple[Path, ...], options: SlangOptions
) -> list[str]:
    arguments = ["--single-unit"] if sources.single_unit else []
    arguments.extend(options._compiler_args())
    arguments.extend(_include_arguments(sources, options))
    for top in sources.tops:
        arguments.extend(("--top", top))
    for define in sources.defines:
        arguments.extend(("-D", define))
    for library in sources._analysis_vlibs:
        arguments.extend(("-y" if library.is_dir() else "-v", _driver_path(library.resolve())))
    arguments.extend(_driver_path(path) for path in resolved_files)
    return arguments


def _include_arguments(sources: SourceList, options: SlangOptions) -> Iterator[str]:
    if options.tool_cwd is not None:
        yield from ("--disable-local-includes", "-I", str(options.tool_cwd))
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


def compile_sources(sources: SourceList, options: SlangOptions) -> CompiledInputs:
    """Compile the prepared inputs once."""
    files = _resolve_files(sources._analysis_files)
    owners = dict(zip(files, sources._analysis_files, strict=True))
    driver = _parse_sources(_arguments(sources, files, options))
    check_parse_limit(
        driver.syntaxTrees, driver.sourceManager, sources, local_only=options.local_only
    )
    return CompiledInputs(
        driver,
        driver.createCompilation(),
        owners,
        driver.sourceManager.getAllBuffers(),
        sources,
        options,
    )
