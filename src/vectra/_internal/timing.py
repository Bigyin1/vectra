"""Elapsed time and progress messages shared by Vectra and flow stages."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter


@contextmanager
def measure(label: str, logger: logging.Logger) -> Iterator[None]:
    if not logger.isEnabledFor(logging.INFO):
        yield
        return
    logger.info("%s...", label)
    start = perf_counter()
    outcome = "stopped"
    try:
        yield
        outcome = "completed"
    finally:
        elapsed = (perf_counter() - start) * 1000
        logger.info("%s %s in %.1f ms", label, outcome, elapsed)
