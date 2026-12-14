"""Scope Conan's process-wide output settings to Vectra operations."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from threading import RLock, get_ident
from typing import cast

from conan.api.output import LEVEL_ERROR, ConanOutput  # type: ignore[import-untyped]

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
    """Apply Conan verbosity while keeping native diagnostics visible in quiet mode."""
    with _OUTPUT_LOCK:
        original_level = ConanOutput.get_output_level()
        original_error = ConanOutput.error
        original_warning = ConanOutput.warning
        owner = get_ident()

        def error(output: ConanOutput, msg: str, error_type: str | None = None) -> ConanOutput:
            msg = _URL_USERINFO.sub("***@", str(msg))
            if output._conan_output_level > LEVEL_ERROR:
                # Conan also uses quiet to suppress subprocess output. Override only this message.
                report = copy(output)
                report._conan_output_level = LEVEL_ERROR
                original_error(report, msg, error_type)
                return output
            return cast(ConanOutput, original_error(output, msg, error_type))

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
            return cast(
                "ConanOutput | None",
                original_warning(output, _URL_USERINFO.sub("***@", str(msg)), warn_tag),
            )

        try:
            level = _LEVEL.get()
            ConanOutput.define_log_level(level)
            ConanOutput.error = error
            ConanOutput.warning = warning
            yield level
        finally:
            ConanOutput.error = original_error
            ConanOutput.warning = original_warning
            ConanOutput.set_output_level(original_level)


def conan_detail(error: Exception) -> str:
    """Retain Conan's diagnostic without any URL user-info credentials."""
    return _URL_USERINFO.sub("***@", str(error).strip())
