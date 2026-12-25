"""Settings bound to one target, validated when its tool is used."""

from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    DirectoryPath,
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
    args: tuple[Argument, ...] = ()
    tool_cwd: DirectoryPath | None = Path(".")


class SimulationOptions(CompilationOptions):
    args: tuple[Argument, ...] = ()
    run_args: tuple[Argument, ...] = ()
