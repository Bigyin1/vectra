"""Shared YAML parsing, RTL settings and command verbosity."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, DirectoryPath, Field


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


class RtlOptions(BaseModel):
    """RTL defaults for a root manifest and explicit source list overrides."""

    model_config = ConfigDict(extra="forbid", strict=True)
    auto_incdirs: bool = False
    tool_cwd: DirectoryPath | None = Field(default=Path("."), strict=False)
    single_unit: bool = True
    sort_packages: bool = True


@contextmanager
def _verbosity(level: LogLevel) -> Iterator[None]:
    from .conan.output import conan_log_level

    logger = logging.getLogger("vectra")
    previous = logger.level
    with conan_log_level(level.value):
        logger.setLevel(_LOG_LEVELS[level])
        try:
            yield
        finally:
            logger.setLevel(previous)
