"""Shared Typer options, invocation context and error reporting."""

import logging
import re
import shlex
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from typing import Annotated, TextIO, cast

import typer

from .._internal.config import LogLevel, _verbosity
from .._internal.errors import CatalogError
from .._internal.log_sections import (
    cli_message,
    file_links,
    strip_ansi_colors,
)
from .._internal.packages.catalog import Catalog
from .._internal.rtl.sources.fileset import FLAG_PATTERN, RESERVED_FLAGS
from .._internal.rtl.tools.runner import ToolInterrupted

RtlFlags = Annotated[
    list[str] | None,
    typer.Option("--flag", help="Set a global RTL flag NAME or NAME=VALUE. Repeatable."),
]


def parse_tool_options(values: list[str] | None) -> tuple[str, ...]:
    """Accept repeated arguments or a quoted group of arguments like FuseSoC."""
    result = []
    for value in values or ():
        try:
            args = shlex.split(value)
        except ValueError as error:
            raise typer.BadParameter(f"Invalid tool options: {error}") from error
        if not args or any(not arg or re.search(r"[\x00\r\n]", arg) for arg in args):
            raise typer.BadParameter("Expected nonempty, single-line tool arguments")
        result.extend(args)
    return tuple(result)


def parse_flags(values: list[str] | None) -> dict[str, str]:
    result = {}
    for item in values or ():
        key, sep, value = item.partition("=")
        if not re.fullmatch(FLAG_PATTERN, key) or (sep and not value.strip()):
            raise typer.BadParameter(f"Expected NAME or NAME=VALUE for --flag, got {item!r}")
        if key in RESERVED_FLAGS:
            raise typer.BadParameter(f"Reserved RTL flag {key!r} cannot be set with --flag")
        result[key] = value if sep else "true"
    return result


class _CliLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        typer.echo(cli_message(self.format(record)), err=True)


_CLI_LOG_HANDLER = _CliLogHandler()


@contextmanager
def _vectra_log_level(level: LogLevel) -> Iterator[None]:
    logger = logging.getLogger("vectra")
    previous_propagate = logger.propagate
    handler_present = _CLI_LOG_HANDLER in logger.handlers
    logger.addHandler(_CLI_LOG_HANDLER)
    logger.propagate = False
    try:
        with _verbosity(level):
            yield
    finally:
        if not handler_present:
            logger.removeHandler(_CLI_LOG_HANDLER)
        logger.propagate = previous_propagate


def _set_log_level(ctx: typer.Context, value: LogLevel | None) -> LogLevel | None:
    if ctx.resilient_parsing:
        return value
    ctx.with_resource(_vectra_log_level(value or LogLevel.WARNING))
    return value


LogLevelOption = Annotated[
    LogLevel | None,
    typer.Option(
        "--log-level",
        callback=_set_log_level,
        help="Log level for Vectra and Conan. Defaults to warning. "
        "CONAN_LOG_LEVEL overrides Conan verbosity.",
    ),
]


class _DiagnosticLog:
    def __init__(self, terminal: TextIO, log: TextIO) -> None:
        self._terminal = terminal
        self._log = log

    def write(self, text: str) -> int:
        written = self._terminal.write(text)
        self._log.write(strip_ansi_colors(text))
        return written

    def flush(self) -> None:
        self._terminal.flush()
        self._log.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._terminal, name)


def _set_log_file(ctx: typer.Context, path: Path | None) -> Path | None:
    if path is None or ctx.resilient_parsing:
        return path
    try:
        log = ctx.with_resource(
            path.expanduser().open("a", encoding="utf-8", errors="backslashreplace")
        )
    except (OSError, RuntimeError) as error:
        raise typer.BadParameter(str(error), param_hint="--log-file") from error
    ctx.with_resource(file_links())
    ctx.with_resource(redirect_stderr(cast(TextIO, _DiagnosticLog(sys.stderr, log))))
    return path


LogFileOption = Annotated[
    Path | None,
    typer.Option(
        "--log-file",
        dir_okay=False,
        callback=_set_log_file,
        help="Append diagnostics from stderr to this file.",
    ),
]

DevOption = Annotated[
    bool, typer.Option("--dev/--no-dev", help="Include the working recipe's test_requires.")
]
RecipeOption = Annotated[
    Path, typer.Option("--recipe", exists=True, dir_okay=False, readable=True, help="Recipe file.")
]


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except KeyboardInterrupt as error:
        code = 128 + error.signum if isinstance(error, ToolInterrupted) else 130
        typer.echo("Interrupted.", err=True)
        raise typer.Exit(code) from error
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def catalog_for_context(ctx: typer.Context) -> Catalog:
    factory = Catalog if ctx.obj is None else cast(Callable[[], Catalog], ctx.obj)
    return factory()
