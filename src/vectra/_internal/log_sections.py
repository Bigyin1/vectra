"""Nested diagnostic sections shared by source resolution and the CLI."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired

_URL_USERINFO = re.compile(r"(?<=://)[^/\s@]+@")
_ANSI_COLOR = re.compile(r"\x1b\[[0-9;:]*m")
_indent = ContextVar("vectra_debug_indent", default="")
_file_links = ContextVar("file_links", default=False)


@contextmanager
def file_links(*, enabled: bool = True) -> Iterator[None]:
    token = _file_links.set(enabled)
    try:
        yield
    finally:
        _file_links.reset(token)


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


def source_location(path: Path) -> str:
    """Format a known source location without guessing paths in third-party messages."""
    return path.absolute().as_uri() if _file_links.get() else str(path)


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
