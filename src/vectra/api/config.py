"""Configuration supplied by a flow for one Vectra invocation."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from enum import Enum
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import Self

from .._internal.yaml import UniqueKeyLoader as UniqueKeyLoader
from .errors import InvalidPackage

CONFIG_FILENAME = "vectra.yaml"


class LogLevel(str, Enum):
    """Verbosity shared by Vectra, flow loggers, and Conan."""

    QUIET = "quiet"
    WARNING = "warning"
    STATUS = "status"
    DEBUG = "debug"


_LOG_LEVELS = {
    LogLevel.QUIET: logging.ERROR,
    LogLevel.WARNING: logging.WARNING,
    LogLevel.STATUS: logging.INFO,
    LogLevel.DEBUG: logging.DEBUG,
}


class DiagnosticsOptions(BaseModel):
    """Configure diagnostic display limits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_items: int = Field(default=12, gt=0, strict=True)
    max_errors: int | None = Field(default=None, gt=0, strict=True)
    file_links: bool | None = None


def read_yaml(path: Path) -> dict[str, object]:
    with path.open(encoding="utf-8") as stream:
        data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Expected a mapping")
    return data


class VectraConfig(BaseModel):
    """Vectra settings with flow-specific top-level fields available in model_extra."""

    model_config = ConfigDict(extra="allow", frozen=True)

    log_level: LogLevel | None = None
    log_file: Path | None = None
    diagnostics: DiagnosticsOptions = Field(default_factory=DiagnosticsOptions)

    @model_validator(mode="after")
    def _validate_flow_fields(self) -> Self:
        if "component_results" in (self.model_extra or {}):
            raise ValueError("Move component_results to the primary conanfile.py")
        return self

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a specific configuration file."""
        try:
            return cls.model_validate(read_yaml(path))
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error

    @contextmanager
    def logging_context(self) -> Iterator[None]:
        from .._internal.log_sections import diagnostic_settings, log_to_file

        with ExitStack() as stack:
            if self.log_level is not None:
                stack.enter_context(_verbosity(self.log_level))
            if self.log_file is not None:
                stack.enter_context(log_to_file(self.log_file))
            stack.enter_context(diagnostic_settings(self.diagnostics))
            yield


@contextmanager
def _verbosity(level: LogLevel) -> Iterator[None]:
    from .._internal.conan.output import conan_log_level

    logger = logging.getLogger("vectra")
    previous = logger.level
    with conan_log_level(level.value):
        logger.setLevel(_LOG_LEVELS[level])
        try:
            yield
        finally:
            logger.setLevel(previous)
