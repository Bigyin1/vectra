"""Elapsed time and progress messages shared by Vectra and flow stages."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import perf_counter


@contextmanager
def measure(
    label: str | None,
    logger: logging.Logger,
    *,
    record: Callable[[float], None] | None = None,
) -> Iterator[None]:
    announce = label is not None and logger.isEnabledFor(logging.INFO)
    if not announce and record is None:
        yield
        return
    if announce:
        logger.info("%s...", label)
    start = perf_counter()
    outcome = "stopped"
    try:
        yield
        outcome = "completed"
    finally:
        elapsed = (perf_counter() - start) * 1000
        if record is not None:
            record(elapsed)
        if announce:
            logger.info("%s %s in %.1f ms", label, outcome, elapsed)
