"""Nested diagnostic sections shared by source resolution and the CLI."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..api.config import DiagnosticsOptions

_URL_USERINFO = re.compile(r"(?<=://)[^/\s@]+@")
_ANSI_COLOR = re.compile(r"\x1b\[[0-9;:]*m")
_indent = ContextVar("vectra_debug_indent", default="")
_settings: ContextVar[DiagnosticsOptions | None] = ContextVar("diagnostics", default=None)
_log_path: ContextVar[Path | None] = ContextVar("log_path", default=None)


@contextmanager
def diagnostic_settings(options: DiagnosticsOptions) -> Iterator[None]:
    token = _settings.set(options)
    try:
        yield
    finally:
        _settings.reset(token)


def item_limit() -> int:
    options = _settings.get()
    return options.max_items if options else 12


def error_limit() -> int | None:
    options = _settings.get()
    return options.max_errors if options else None


def display_errors(design: tuple[str, ...], order: tuple[str, ...]) -> str:
    """Prioritize file-order problems within the configured total error budget."""
    limit = error_limit()
    omitted = 0
    messages: list[str] = []
    for title, errors in (("File order and input errors", order), ("Design errors", design)):
        if shown := errors[:limit]:
            messages.extend((title, *shown))
        if limit is not None:
            limit -= len(shown)
        omitted += len(errors) - len(shown)
    if omitted:
        messages.append(f"... (+{omitted} more errors)")
    return "\n".join(messages)


def redact_url_credentials(text: str) -> str:
    """Hide URL user information in diagnostics and captured subprocess output."""
    return _URL_USERINFO.sub("***@", text)


def error_detail(error: Exception) -> str:
    """Keep useful diagnostics even when an SDK or subprocess omits the message."""
    message = str(error).strip()
    if not message or (message == "None" and error.args == (None,)):
        message = type(error).__name__
        if error.__cause__ is not None:
            message = f"{message}: {error.__cause__}"
    if isinstance(error, (CalledProcessError, TimeoutExpired)) and error.stderr:
        stderr = error.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        message = f"{message}\n{stderr.strip()}"
    return redact_url_credentials(message)


def strip_ansi_colors(text: str) -> str:
    """Remove terminal styling without changing indentation, line breaks or file links."""
    return _ANSI_COLOR.sub("", text)


class _LogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return strip_ansi_colors(cli_message(super().format(record)))


@contextmanager
def log_to_file(path: Path, *, cli: bool = False) -> Iterator[None]:
    """The CLI already mirrors stderr, so a nested API call needs no second sink."""
    if _log_path.get() == path:
        yield
        return
    token = _log_path.set(path)
    try:
        if cli:
            yield
            return
        logger = logging.getLogger("vectra")
        handler = logging.FileHandler(
            path.expanduser(), encoding="utf-8", errors="backslashreplace"
        )
        handler.setFormatter(_LogFormatter())
        # A file handler disables Python's fallback stderr output in a bare flow.
        console = None if logger.hasHandlers() else logging.StreamHandler()
        if console:
            console.setLevel(logging.WARNING)
            logger.addHandler(console)
        logger.addHandler(handler)
        try:
            yield
        finally:
            if console:
                logger.removeHandler(console)
            logger.removeHandler(handler)
            handler.close()
    finally:
        _log_path.reset(token)


def source_location(path: Path, line: int = 0, column: int = 0) -> str:
    """Format a known source location without guessing paths in third-party messages."""
    options = _settings.get()
    links = options.file_links if options else None
    if links is None:
        links = _log_path.get() is not None
    if links:
        uri = path.absolute().as_uri()
        if line:
            uri += f"#L{line}"
            if column:
                uri += f",{column}"
        return uri
    position = f"{path}:{line}" if line else str(path)
    return f"{position}:{column}" if column else position


@contextmanager
def section(logger: logging.Logger, title: str, *args: object) -> Iterator[None]:
    """Group debug output for this call without changing a host's logging configuration."""
    if not logger.isEnabledFor(logging.DEBUG):
        yield
        return
    logger.debug(title, *args)
    token = _indent.set(_indent.get() + "    ")
    try:
        yield
    finally:
        _indent.reset(token)


def cli_message(message: str) -> str:
    """Keep continuation lines under the record that produced them."""
    prefix = _indent.get()
    if "\n" in message and logging.getLogger("vectra").isEnabledFor(logging.DEBUG):
        message = message.replace("\n", f"\n{prefix}    ")
    return f"{prefix}{message}" if prefix else f"vectra: {message}"
