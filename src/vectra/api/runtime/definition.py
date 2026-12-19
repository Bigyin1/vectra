"""A flow declares transformations separately from project recipes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Generic, TypeAlias

from typing_extensions import TypeVar

from ... import timed
from ..errors import InvalidPackage
from ..records import JSON, Record
from ..rtl import RtlPackage
from .outputs import StagePackage

if TYPE_CHECKING:
    from .context import RecipeContext


InputPackage: TypeAlias = Record | RtlPackage | StagePackage
ResultT_co = TypeVar("ResultT_co", bound=InputPackage, default=InputPackage, covariant=True)


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Stage outputs require non-empty string roles")


@dataclass(frozen=True, eq=False)
class Stage(Generic[ResultT_co]):
    """A named producer. Input types describe contracts, independent of versions."""

    name: str
    result: type[ResultT_co]
    context: type[RecipeContext]
    inputs: tuple[type, ...] = ()
    run: Callable[..., StageResult] | None = None
    check_input: Callable[[StagePackage], None] | None = None

    def __post_init__(self) -> None:
        if not self.name or len(set(self.inputs)) != len(self.inputs):
            raise InvalidPackage(f"Duplicate input or empty stage name for {self.name!r}")

    def _check_inputs(self, stages: tuple[Stage, ...], chosen: set[str]) -> dict[str, Stage]:
        """Each contract must match exactly one distinct upstream producer."""
        parents = {s.name: s for s in stages if s is not self and s.name in chosen}
        matched = set()
        for contract in self.inputs:
            matches = [s.name for s in parents.values() if issubclass(s.result, contract)]
            if len(matches) == 1:
                matched.add(matches[0])
        if matched != chosen or len(matched) != len(self.inputs):
            expected = tuple(self._input_choices(stages, kind) for kind in self.inputs)
            raise InvalidPackage(
                f"Stage {self.name!r} requires upstream stages {expected}, got {sorted(chosen)}"
            )
        return parents

    def _input_choices(self, stages: tuple[Stage, ...], contract: type) -> str:
        names = (s.name for s in stages if s is not self and issubclass(s.result, contract))
        return " or ".join(names) or contract.__name__

    def _check_result_type(self, actual: type[InputPackage]) -> None:
        """A stage with the same name in another flow can have a different result."""
        if not issubclass(actual, self.result):
            raise InvalidPackage(
                f"Stage {self.name!r} returns {actual.__name__}, expected {self.result.__name__}"
            )

    def _wrap(self, record: Record) -> StagePackage:
        """Check the concrete producer identity before checking its schema."""
        if record.stage != self.name or not issubclass(self.result, StagePackage):
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.name!r}")
        return self.result(record)

    def _transform(self, context: RecipeContext, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        from .stage import StageContext

        if isinstance(context, StageContext) and context.definition is not self:
            raise InvalidPackage(f"Expected context for {self.name}, got {context.definition.name}")
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _validate_result(self, result: StageResult) -> None:
        if "outputs" in result.metadata:
            raise InvalidPackage("Stage metadata reserves the outputs key")
        if issubclass(self.result, StagePackage):
            self.result._validate_outputs(self.name, result.outputs)
