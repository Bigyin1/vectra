"""Scope Conan's process-wide output settings to Vectra operations."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock, get_ident
from typing import cast

from conan.api.output import ConanOutput  # type: ignore[import-untyped]

_LEVEL = ContextVar("vectra_conan_log_level", default="warning")
_OUTPUT_LOCK = RLock()
_DOTTED_NAME_WARNING = re.compile(
    r"Name containing special chars is discouraged '[\w.-]*\.[\w.-]*'"
)
_URL_USERINFO = re.compile(r"(?<=://)[^/\s@]+@")


@contextmanager
def conan_log_level(level: str) -> Iterator[None]:
    token = _LEVEL.set(level)
    try:
        yield
    finally:
        _LEVEL.reset(token)


@contextmanager
def conan_output() -> Iterator[str]:
    """Apply native verbosity and filter the untagged dotted-name warning."""
    with _OUTPUT_LOCK:
        original_level = ConanOutput.get_output_level()
        original_warning = ConanOutput.warning
        owner = get_ident()

        def warning(
            output: ConanOutput, msg: str, warn_tag: str | None = None
        ) -> ConanOutput | None:
            if (
                get_ident() == owner
                and warn_tag is None
                and isinstance(msg, str)
                and _DOTTED_NAME_WARNING.fullmatch(msg)
            ):
                return output
            return cast("ConanOutput | None", original_warning(output, msg, warn_tag))

        try:
            level = _LEVEL.get()
            ConanOutput.define_log_level(level)
            ConanOutput.warning = warning
            yield level
        finally:
            ConanOutput.warning = original_warning
            ConanOutput.set_output_level(original_level)


def conan_detail(error: Exception) -> str:
    """Retain Conan's diagnostic without any URL user-info credentials."""
    return _URL_USERINFO.sub("***@", str(error).strip())
