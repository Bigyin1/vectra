"""Configuration supplied by a flow for one Vectra invocation."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from enum import Enum
from pathlib import Path
from typing import Annotated

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, field_validator
from typing_extensions import Self

from .._internal.yaml import UniqueKeyLoader
from ._rtl_configuration import DEFAULT_TIMESCALE
from ._rtl_configuration import Ordering as Ordering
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
    """Display limits leave the underlying compiler diagnostics intact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_items: int = Field(default=12, gt=0, strict=True)
    max_errors: int | None = Field(default=None, gt=0, strict=True)
    file_links: bool | None = None


class ReportOptions(BaseModel):
    """Optional snapshots of one RTL resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    directory: Path = Path(".vectra/reports")
    compile_inputs: bool = False
    dependency_tree: bool = False
    single_unit: bool = False

    @property
    def enabled(self) -> bool:
        """Whether to capture any reports for this invocation."""
        return self.single_unit or self.compile_inputs or self.dependency_tree


class SingleUnitOptions(BaseModel):
    """Sort packages and optionally narrow inputs for selected tops."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ordering: Ordering = Ordering.PACKAGES
    narrow: bool = False


class VectraConfig(BaseModel):
    """Vectra settings with flow-specific top-level fields available in model_extra."""

    model_config = ConfigDict(extra="allow", frozen=True)

    testbench_patterns: tuple[Annotated[str, Field(min_length=1)], ...] = ("tb", "tb_*", "*_tb")
    auto_incdirs: bool = False
    tool_cwd: DirectoryPath | None = Path(".")
    timescale: str | None = DEFAULT_TIMESCALE
    log_level: LogLevel | None = None
    log_file: Path | None = None
    diagnostics: DiagnosticsOptions = Field(default_factory=DiagnosticsOptions)
    reports: ReportOptions = Field(default_factory=ReportOptions)
    single_unit: SingleUnitOptions = Field(default_factory=SingleUnitOptions)

    @field_validator("timescale")
    @classmethod
    def _validate_timescale(cls, value: str | None) -> str | None:
        if value is None:
            return None
        from pyslang import TimeScale

        if TimeScale.fromString(value) is None:
            raise ValueError("Expected a valid time unit and precision such as 1ns/1ps, or null")
        return value

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a specific configuration file."""
        try:
            with path.open(encoding="utf-8") as stream:
                data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
            return cls.model_validate({} if data is None else data)
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error

    @contextmanager
    def _logging(self) -> Iterator[None]:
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
    from .._internal.client.output import conan_log_level

    logger = logging.getLogger("vectra")
    previous = logger.level
    with conan_log_level(level.value):
        logger.setLevel(_LOG_LEVELS[level])
        try:
            yield
        finally:
            logger.setLevel(previous)
