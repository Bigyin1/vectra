"""Vectra: hardware component representations and dependencies backed by Conan."""

import logging
from contextlib import AbstractContextManager

from ._internal import timing


def get_logger(name: str) -> logging.Logger:
    """Return a named flow logger that follows Vectra's CLI logging settings."""
    return logging.getLogger(__name__).getChild(name)


def timed(label: str, *, logger: logging.Logger | None = None) -> AbstractContextManager[None]:
    """Log the start, outcome and elapsed time of a flow stage at INFO level."""
    return timing.measure(label, logger or logging.getLogger(__name__))


__all__ = ["get_logger", "timed"]
