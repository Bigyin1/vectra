"""Settings interpreted only by the explicit Slang tool."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ....api.errors import InvalidPackage

if TYPE_CHECKING:
    from ....api.config import VectraConfig


class SlangOptions(BaseModel):
    """PySlang compiler settings and the default destination of the CLI report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    timescale: str | None = "1ns/1ps"
    compat_vcs: bool = Field(default=False, strict=True)
    warnings: bool = Field(default=False, strict=True)
    local_only: bool = Field(default=False, strict=True)
    args: tuple[str, ...] = ()
    report: Path = Path(".vectra/reports/slang.yaml")

    @classmethod
    def from_config(cls, config: VectraConfig) -> SlangOptions:
        """Read only the tool's own section when the caller requests a check."""
        try:
            return cls.model_validate((config.model_extra or {}).get("slang", {}))
        except ValueError as error:
            raise InvalidPackage(f"Invalid slang settings: {error}") from error

    def _compiler_args(self) -> Iterator[str]:
        """Arguments for the explicit check."""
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
        import re

        unit = r"(1|10|100)\s*([munpf]?s)"
        if not (match := re.fullmatch(rf"{unit}\s*/\s*{unit}", value)):
            raise ValueError("Expected a valid time unit and precision such as 1ns/1ps, or null")
        units = ("fs", "ps", "ns", "us", "ms", "s")
        size, scale, precision, step = match.groups()
        if (units.index(step), int(precision)) > (units.index(scale), int(size)):
            raise ValueError("Time precision must not exceed the time unit")
        return value
