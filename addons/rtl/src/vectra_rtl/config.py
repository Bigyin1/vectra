"""RTL settings layered on the shared Vectra configuration."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, field_validator, model_validator
from typing_extensions import Self

from vectra.api.config import VectraConfig, read_yaml
from vectra.api.errors import InvalidPackage


class SlangOptions(BaseModel):
    """PySlang compiler settings and the default destination of the CLI report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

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


def _dependency_auto_incdirs(path: Path | None) -> bool | None:
    """Read only the package-local switch. Other settings belong to its own flow."""
    if path is None:
        return None
    try:
        data = read_yaml(path)
        if "auto_incdirs" not in data:
            return None
        return RtlConfig.model_validate({"auto_incdirs": data["auto_incdirs"]}).auto_incdirs
    except FileNotFoundError:
        return None
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise InvalidPackage(f"Invalid Vectra configuration {path}: {error}") from error


class RtlConfig(VectraConfig):
    """Options for source selection and Slang."""

    auto_incdirs: bool = False
    tool_cwd: DirectoryPath | None = Path(".")
    slang: SlangOptions = Field(default_factory=SlangOptions)
    single_unit: bool = Field(default=True, strict=True)
    sort_packages: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def _validate_rtl_fields(self) -> Self:
        unsupported = {"ordering", "narrow", "timescale", "reports"}.intersection(
            self.model_extra or {}
        )
        if unsupported:
            raise ValueError(f"Unsupported Vectra settings: {', '.join(sorted(unsupported))}")
        return self
