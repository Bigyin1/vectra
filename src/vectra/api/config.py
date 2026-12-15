"""Configuration supplied by a flow for one Vectra invocation."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from enum import Enum
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, field_validator, model_validator
from typing_extensions import Self

from .._internal.yaml import UniqueKeyLoader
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


class LoggingOptions(BaseModel):
    """Logging defaults for the flow, Vectra and Conan."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    level: LogLevel | None = None
    file: Path | None = None


class RtlOptions(BaseModel):
    """RTL input selection and compilation settings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    auto_incdirs: bool = False
    single_unit: bool = Field(default=True, strict=True)
    sort_packages: bool = Field(default=True, strict=True)


class DiagnosticsOptions(BaseModel):
    """Configure diagnostic display limits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_items: int = Field(default=12, gt=0, strict=True)
    max_errors: int | None = Field(default=None, gt=0, strict=True)
    file_links: bool | None = None


class SlangOptions(BaseModel):
    """PySlang compiler settings and the default destination of the CLI report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_cwd: DirectoryPath | None = Path(".")
    timescale: str | None = "1ns/1ps"
    compat_vcs: bool = Field(default=False, strict=True)
    warnings: bool = Field(default=False, strict=True)
    local_only: bool = Field(default=False, strict=True)
    args: tuple[str, ...] = ()
    report: Path = Path(".vectra/reports/slang.yaml")

    def _compiler_args(self) -> Iterator[str]:
        """Flags shared by package sorting, top selection and the explicit check."""
        if self.compat_vcs:
            yield "--compat=vcs"
        yield "-Wextra" if self.warnings else "-Wnone"
        if self.timescale is not None:
            yield from ("--timescale", self.timescale)
        yield from self.args

    @field_validator("args")
    @classmethod
    def _compiler_options(cls, args: tuple[str, ...]) -> tuple[str, ...]:
        """Keep compiler options separate from Vectra's input selection."""
        options = (
            "--allow-",
            "--relax-",
            "--max-",
            "--ignore-",
            "--disallow-",
            "--std=",
            "-G",
        )
        for arg in args:
            if arg.startswith("--compat"):
                raise ValueError("Set slang.compat_vcs instead of passing --compat in slang.args")
            if not arg.startswith(options) or arg == "-G":
                raise ValueError(
                    f"Unsupported Slang option {arg!r}. Use one compiler flag per item."
                )
        return args

    @field_validator("timescale")
    @classmethod
    def _validate_timescale(cls, value: str | None) -> str | None:
        if value is None:
            return None
        from pyslang import TimeScale

        if TimeScale.fromString(value) is None:
            raise ValueError("Expected a valid time unit and precision such as 1ns/1ps, or null")
        return value


def _read_yaml(path: Path) -> dict[str, object]:
    with path.open(encoding="utf-8") as stream:
        data = yaml.load(stream, Loader=UniqueKeyLoader)  # noqa: S506 - safe loader subclass
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Expected a mapping")
    return data


_MOVED_SETTINGS = {
    "log_level": "logging.level",
    "log_file": "logging.file",
    "auto_incdirs": "rtl.auto_incdirs",
    "single_unit": "rtl.single_unit",
    "sort_packages": "rtl.sort_packages",
    "tool_cwd": "slang.tool_cwd",
    "timescale": "slang.timescale",
}


def _reject_flat_settings(data: dict[str, object]) -> None:
    moves = [f"{old} -> {new}" for old, new in _MOVED_SETTINGS.items() if old in data]
    if moves:
        raise ValueError(f"Move these Vectra settings into their sections: {', '.join(moves)}")


def _include_override(data: dict[str, object]) -> bool | None:
    if "auto_incdirs" in data:
        _reject_flat_settings(data)
    rtl = data.get("rtl", {})
    if not isinstance(rtl, dict):
        raise ValueError("Expected a mapping for rtl")
    if "auto_incdirs" not in rtl:
        return None
    return RtlOptions.model_validate({"auto_incdirs": rtl["auto_incdirs"]}).auto_incdirs


def _dependency_auto_incdirs(path: Path | None) -> bool | None:
    """Read only the package-local switch. Other settings belong to its own flow."""
    if path is None:
        return None
    try:
        data = _read_yaml(path)
        return _include_override(data)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error


class VectraConfig(BaseModel):
    """Vectra settings with flow-specific top-level fields available in model_extra."""

    model_config = ConfigDict(extra="allow", frozen=True)

    logging: LoggingOptions = Field(default_factory=LoggingOptions)
    rtl: RtlOptions = Field(default_factory=RtlOptions)
    slang: SlangOptions = Field(default_factory=SlangOptions)
    diagnostics: DiagnosticsOptions = Field(default_factory=DiagnosticsOptions)

    @model_validator(mode="after")
    def _validate_flow_fields(self) -> Self:
        extra = self.model_extra or {}
        _reject_flat_settings(extra)
        unsupported = {"ordering", "narrow", "reports"}.intersection(extra)
        if unsupported:
            raise ValueError(f"Unsupported Vectra settings: {', '.join(sorted(unsupported))}")
        return self

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a specific configuration file."""
        try:
            return cls.model_validate(_read_yaml(path))
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error

    @contextmanager
    def _logging(self) -> Iterator[None]:
        from .._internal.log_sections import diagnostic_settings, log_to_file

        with ExitStack() as stack:
            if self.logging.level is not None:
                stack.enter_context(_verbosity(self.logging.level))
            if self.logging.file is not None:
                stack.enter_context(log_to_file(self.logging.file))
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
