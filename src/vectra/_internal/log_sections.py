"""Nested diagnostic sections shared by source resolution and the CLI."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_indent = ContextVar("vectra_debug_indent", default="")
_file_links = ContextVar("vectra_file_links", default=False)


@contextmanager
def file_links() -> Iterator[None]:
    """Use editor links for the duration of a CLI invocation with a log file."""
    token = _file_links.set(True)
    try:
        yield
    finally:
        _file_links.reset(token)


def source_location(path: Path, line: int = 0, column: int = 0) -> str:
    """Format a known source location without guessing paths in third-party messages."""
    if _file_links.get():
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
