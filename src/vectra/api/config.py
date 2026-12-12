"""Configuration supplied by a flow for one Vectra invocation."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from enum import Enum
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing_extensions import Self

from .._internal.yaml import UniqueKeyLoader
from .errors import InvalidPackage

CONFIG_FILENAME = ".vectra.yaml"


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


class SingleUnitMode(str, Enum):
    """Ways for a flow to prepare an experimental single-unit list."""

    OFF = "off"
    CHECK = "check"
    SORT_PACKAGES = "sort_packages"
    NARROW = "narrow"
    ORDER = "order"


class CheckErrorPolicy(str, Enum):
    """How the flow handles diagnostics on a prepared single unit."""

    ERROR = "error"
    WARN = "warn"


class ExperimentalOptions(BaseModel):
    """Source preparation settings for one Vectra invocation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    single_unit: SingleUnitMode = SingleUnitMode.SORT_PACKAGES
    on_check_error: CheckErrorPolicy = CheckErrorPolicy.ERROR

    @field_validator("single_unit", mode="before")
    @classmethod
    def _mode(cls, value: object) -> object:
        # PyYAML also reads an unquoted "off" as false.
        return SingleUnitMode.OFF if value is False else value


class VectraConfig(BaseModel):
    """Configuration loaded and passed to Vectra by its calling flow."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    log_level: LogLevel | None = None
    experimental: ExperimentalOptions = Field(default_factory=ExperimentalOptions)

    @property
    def uses_single_unit(self) -> bool:
        """Whether to prepare a single-unit list for this invocation."""
        return self.experimental.single_unit is not SingleUnitMode.OFF

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a specific configuration file."""
        try:
            with path.open(encoding="utf-8") as stream:
                data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
            return cls.model_validate({} if data is None else data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error

    def _logging(self) -> AbstractContextManager[None]:
        return nullcontext() if self.log_level is None else _verbosity(self.log_level)


@contextmanager
def _verbosity(level: LogLevel) -> Iterator[None]:
    from .._internal.client.output import conan_log_level

    logger = logging.getLogger("vectra")
    previous = logger.level
    with conan_log_level(level.value):
        logger.setLevel(_LOG_LEVELS[level])
        try:
            yield
        finally:
            logger.setLevel(previous)
