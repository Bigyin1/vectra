"""Settings bound to one target, validated when its tool is used."""

from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    DirectoryPath,
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
)
from typing_extensions import Self

from ...errors import InvalidPackage
from ..model import SourceList

Argument = Annotated[str, StringConstraints(pattern=r"^[^\x00\r\n]+$")]


class CompilationOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    single_unit: StrictBool = True

    @classmethod
    def for_target(cls, sources: SourceList, name: str) -> Self:
        """Validate only the tool being invoked."""
        try:
            return cls.model_validate(sources.tools.get(name, {}))
        except ValidationError as error:
            raise InvalidPackage(
                f"Invalid targets.{sources.target}.tools.{name}: {error}"
            ) from error


class SlangOptions(CompilationOptions):
    slang_options: tuple[Argument, ...] = ()
    tool_cwd: DirectoryPath | None = Path(".")


class SimulationOptions(CompilationOptions):
    build_options: tuple[Argument, ...] = ()
    run_options: tuple[Argument, ...] = ()


class XceliumOptions(SimulationOptions):
    build_options: tuple[Argument, ...] = Field((), alias="xrun_options")


class VcsOptions(SimulationOptions):
    build_options: tuple[Argument, ...] = Field((), alias="vcs_options")


class VerilatorOptions(SimulationOptions):
    build_options: tuple[Argument, ...] = Field((), alias="verilator_options")


SIMULATOR_OPTIONS: dict[str, type[SimulationOptions]] = {
    "xcelium": XceliumOptions,
    "vcs": VcsOptions,
    "verilator": VerilatorOptions,
}
