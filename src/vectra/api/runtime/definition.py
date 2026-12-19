"""A flow declares transformations separately from project recipes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ... import timed
from ..errors import InvalidPackage
from ..records import JSON, Record
from ..rtl import RtlPackage
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..recipes import PackageRecipe
    from .context import RecipeContext


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Stage outputs require non-empty string roles")


@dataclass(frozen=True, eq=False)
class Stage:
    """A named producer. Input types describe contracts, independent of versions."""

    name: str
    result: type[StagePackage | RtlPackage | Record]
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

    def _wrap(self, record: Record) -> StagePackage:
        """Check the concrete producer identity before checking its schema."""
        if record.stage != self.name or not issubclass(self.result, StagePackage):
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.name!r}")
        return self.result(record)

    def create_context(self, catalog: Catalog, recipe: PackageRecipe) -> RecipeContext:
        """Prepare tool inputs without executing the transformation."""
        from ..recipes import ComponentRecipe, StageRecipe
        from .stage import StageContext

        if isinstance(recipe, ComponentRecipe) and recipe.primary_stage is self:
            return self.context(catalog, recipe)
        if (
            isinstance(recipe, StageRecipe)
            and recipe.definition is self
            and issubclass(self.context, StageContext)
        ):
            return self.context._from_recipe(catalog, recipe)
        actual = recipe.definition.name if isinstance(recipe, StageRecipe) else None
        raise InvalidPackage(f"Expected stage {self.name!r}, got {actual!r}")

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
