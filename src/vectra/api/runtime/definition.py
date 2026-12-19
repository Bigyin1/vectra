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
from .outputs import OutputKind, StagePackage

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..recipes import PackageRecipe
    from .context import RecipeContext


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[OutputKind, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)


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

    def providers(self, stages: tuple[Stage, ...]) -> tuple[tuple[str, ...], ...]:
        """Find eligible suppliers for each input, leaving selection to the recipe."""
        groups = []
        for contract in self.inputs:
            choices = tuple(
                s.name for s in stages if s is not self and issubclass(s.result, contract)
            )
            if not choices:
                raise InvalidPackage(f"{self.name} has no provider for {contract.__name__}")
            groups.append(choices)
        return tuple(groups)

    def wrap(self, record: Record) -> StagePackage:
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
            return self.context.from_recipe(catalog, recipe)
        raise InvalidPackage(
            f"Expected stage {self.name!r}, got {getattr(recipe, 'stage', None)!r}"
        )

    def execute(self, context: RecipeContext, directory: Path) -> StageResult:
        """Run the transformation and validate the concrete output contract."""
        from .stage import StageContext

        if isinstance(context, StageContext) and context.definition is not self:
            raise InvalidPackage(f"Expected context for {self.name}, got {context.definition.name}")
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            produced = self.run(context, directory)
            if "outputs" in produced.metadata:
                raise InvalidPackage("Stage metadata reserves the outputs key")
            if issubclass(self.result, StagePackage):
                self.result.validate_outputs(self.name, produced.outputs)
            return produced
