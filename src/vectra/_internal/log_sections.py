"""Nested diagnostic sections shared by source resolution and the CLI."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_indent = ContextVar("vectra_debug_indent", default="")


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
    return f"{prefix}vectra: {message}"
