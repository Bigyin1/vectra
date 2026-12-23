"""Configuration supplied by a flow for one Vectra invocation."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from enum import Enum
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, model_validator
from typing_extensions import Self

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

    file_links: bool | None = None


class _UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Load YAML with unique keys in each mapping."""

    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        mapping: yaml.MappingNode = super().compose_mapping_node(anchor)
        seen: set[tuple[str, str]] = set()
        for key, _ in mapping.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            identity = (key.tag, key.value)
            if identity in seen:
                raise yaml.constructor.ConstructorError(
                    "while reading a mapping",
                    mapping.start_mark,
                    f"duplicate key {key.value!r}",
                    key.start_mark,
                )
            seen.add(identity)
        return mapping


def _read_yaml(path: Path) -> dict[str, object]:
    """Read a project YAML mapping and reject duplicate keys before validation."""
    try:
        with path.open(encoding="utf-8") as stream:
            data = yaml.load(stream, Loader=_UniqueKeyLoader)  # noqa: S506 - safe loader subclass
    except yaml.YAMLError as error:
        raise ValueError(str(error)) from error
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Expected a mapping")
    return data


def _dependency_auto_incdirs(path: Path | None) -> bool | None:
    """Read only the package-local switch. Other settings belong to its own flow."""
    if path is None:
        return None
    try:
        data = _read_yaml(path)
        if "auto_incdirs" not in data:
            return None
        return VectraConfig.model_validate({"auto_incdirs": data["auto_incdirs"]}).auto_incdirs
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error


class VectraConfig(BaseModel):
    """Vectra settings with flow-specific top-level fields available in model_extra."""

    model_config = ConfigDict(extra="allow", frozen=True)

    auto_incdirs: bool = False
    tool_cwd: DirectoryPath | None = Path(".")
    log_level: LogLevel | None = None
    log_file: Path | None = None
    diagnostics: DiagnosticsOptions = Field(default_factory=DiagnosticsOptions)
    single_unit: bool = Field(default=True, strict=True)
    sort_packages: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def _validate_flow_fields(self) -> Self:
        unsupported = {"ordering", "narrow", "timescale", "reports"}.intersection(
            self.model_extra or {}
        )
        if unsupported:
            raise ValueError(f"Unsupported Vectra settings: {', '.join(sorted(unsupported))}")
        return self

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a specific configuration file."""
        try:
            return cls.model_validate(_read_yaml(path))
        except (OSError, ValueError) as error:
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
    from .._internal.conan.output import conan_log_level

    logger = logging.getLogger("vectra")
    previous = logger.level
    with conan_log_level(level.value):
        logger.setLevel(_LOG_LEVELS[level])
        try:
            yield
        finally:
            logger.setLevel(previous)
