"""Run the optional Slang driver on a prepared RTL source list."""

from collections.abc import Sequence
from pathlib import Path
from shlex import join

from ...errors import InvalidPackage
from ..model import HDL_TYPES, SourceList


def _literal(path: Path) -> str:
    # Slang expands wildcard file arguments even when quoted.
    if "*" in str(path) or "?" in str(path):
        raise InvalidPackage(f"Slang cannot pass this path literally: {path}")
    return str(path.absolute())


def _arguments(sources: SourceList, extra: Sequence[str]) -> list[str]:
    from ..sources.tool_options import SlangOptions

    settings = SlangOptions.for_target(sources, "slang")
    args = ["--single-unit"] if settings.single_unit else []
    if settings.tool_cwd is not None:
        args.extend(("--disable-local-includes", "-I", str(settings.tool_cwd.resolve())))
    for path in sources._ordinary_incdirs:
        args.extend(("-I", str(path)))
    for top in sources.tops:
        args.extend(("--top", top))
    for define in sources.defines:
        args.extend(("-D", define))
    for library in sources._ordinary_vlibs:
        args.extend(("-y" if library.is_dir() else "-v", _literal(library)))
    args.extend(map(_literal, sources._ordinary_files))
    return [*settings.slang_options, *extra, *args]


def run_slang(sources: SourceList, *, args: Sequence[str] = ()) -> bool:
    """Print Slang's own diagnostics and return whether compilation succeeded."""
    try:
        from pyslang.driver import CommandLineOptions, Driver
    except ImportError as error:
        raise InvalidPackage("Install vectra[slang] to use the slang command") from error

    sources = sources.select_types(*HDL_TYPES)
    if not sources.tops:
        raise InvalidPackage("Slang requires a top. Pass TOP or list tops in sources.yaml.")
    if not sources._ordinary_files:
        raise InvalidPackage("Slang requires RTL files outside blackbox File Sets")

    options = CommandLineOptions()
    options.expandEnvVars = False
    options.ignoreProgramName = True
    driver = Driver()
    driver.addStandardArgs()
    return bool(
        driver.parseCommandLine(join(_arguments(sources, args)), options)
        and driver.processOptions()
        and driver.parseAllSources()
        and driver.runFullCompilation(quiet=True)
    )


__all__ = ["run_slang"]
