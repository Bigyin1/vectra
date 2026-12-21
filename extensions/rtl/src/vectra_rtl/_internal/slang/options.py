"""Compiler settings local to an explicit Slang invocation."""

from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict, DirectoryPath, Field, field_validator


class SlangOptions(BaseModel):
    """PySlang compiler settings for one invocation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    timescale: str | None = "1ns/1ps"
    compat_vcs: bool = Field(default=False, strict=True)
    warnings: bool = Field(default=False, strict=True)
    local_only: bool = Field(default=False, strict=True)
    args: tuple[str, ...] = ()
    tool_cwd: DirectoryPath | None = Field(default_factory=Path.cwd)

    def _compiler_args(self) -> Iterator[str]:
        """Compiler flags for the explicit check."""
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
                raise ValueError("Use --compat-vcs to enable compatibility mode")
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
            raise ValueError("Expected a valid time unit and precision such as 1ns/1ps, or none")
        return value
