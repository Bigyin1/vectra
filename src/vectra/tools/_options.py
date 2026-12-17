"""Shared Typer options, invocation context and error reporting."""

import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from typing import Annotated, TextIO, cast

import typer

from .._internal.log_sections import (
    cli_message,
    diagnostic_settings,
    log_to_file,
    strip_ansi_colors,
)
from ..api.catalog import Catalog
from ..api.config import CONFIG_FILENAME, LogLevel, VectraConfig, _verbosity
from ..api.errors import CatalogError, InvalidPackage

_CONFIG_KEY = "vectra.config"
_LOG_FILE_KEY = "vectra.cli_log_file"
_LOG_LEVEL_KEY = "vectra.cli_log_level"
_DEFAULT_CONFIG = VectraConfig()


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
    if value is not None:
        ctx.meta[_LOG_LEVEL_KEY] = value
        ctx.with_resource(_vectra_log_level(value))
    elif _CONFIG_KEY not in ctx.meta and _LOG_LEVEL_KEY not in ctx.meta:
        ctx.with_resource(_vectra_log_level(LogLevel.WARNING))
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


def _load_vectra_config(ctx: typer.Context, path: Path | None) -> Path | None:
    if ctx.resilient_parsing:
        return path
    selected = Path(CONFIG_FILENAME) if path is None else path
    if path is None and not selected.exists():
        return None
    try:
        config = VectraConfig.load(selected)
        ctx.meta["vectra.stage_lock"] = selected.with_name("vectra.lock")
    except InvalidPackage as error:
        raise typer.BadParameter(str(error), param_hint="--config") from error
    if _LOG_FILE_KEY not in ctx.meta and config.log_file is not None:
        _set_log_file(ctx, config.log_file)
    ctx.with_resource(diagnostic_settings(config.diagnostics))
    ctx.meta[_CONFIG_KEY] = config
    if _LOG_LEVEL_KEY not in ctx.meta:
        ctx.with_resource(_vectra_log_level(config.log_level or LogLevel.WARNING))
    return path


ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        dir_okay=False,
        help=f"Vectra settings file. Defaults to {CONFIG_FILENAME} in the working directory.",
        callback=_load_vectra_config,
    ),
]


def stage_lock_path(ctx: typer.Context) -> Path:
    return Path(ctx.meta.get("vectra.stage_lock", "vectra.lock"))


def vectra_config(ctx: typer.Context) -> VectraConfig:
    """Get the flow's configuration, including its explicit log level."""
    config = cast(VectraConfig, ctx.meta.get(_CONFIG_KEY, _DEFAULT_CONFIG))
    return config.model_copy(
        update={
            "log_level": ctx.meta.get(_LOG_LEVEL_KEY, config.log_level),
            "log_file": ctx.meta.get(_LOG_FILE_KEY, config.log_file),
        }
    )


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
    ctx.meta[_LOG_FILE_KEY] = path
    ctx.with_resource(log_to_file(path, cli=True))
    ctx.with_resource(redirect_stderr(cast(TextIO, _DiagnosticLog(sys.stderr, log))))
    return path


LogFileOption = Annotated[
    Path | None,
    typer.Option(
        "--log-file",
        dir_okay=False,
        callback=_set_log_file,
        is_eager=True,  # Select the override before opening any configured file.
        help="Append diagnostics from stderr to this file.",
    ),
]

RecipeOption = Annotated[
    Path, typer.Option("--recipe", exists=True, dir_okay=False, readable=True, help="Recipe file.")
]


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def catalog_for_context(ctx: typer.Context) -> Catalog:
    factory = Catalog if ctx.obj is None else cast(Callable[[], Catalog], ctx.obj)
    return factory()
