"""Vectra: hardware component representations and dependencies backed by Conan."""

import logging


def get_logger(name: str) -> logging.Logger:
    """Return a named flow logger that follows Vectra's CLI logging settings."""
    return logging.getLogger(__name__).getChild(name)


__all__ = ["get_logger"]
