"""Typed inputs and results of a flow stage."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.declarations import stage_references
from ..._internal.publication.inputs import PackageInput
from ..errors import InvalidPackage
from ..records import JSON
from ..stages.component import stage_key, validate_inputs
from .component import ComponentRecipe
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..runtime import StagePackage


@dataclass(frozen=True)
class _Alternatives:
    recipes: tuple[type[ComponentRecipe | StageRecipe], ...]


def one_of(*recipes: type[ComponentRecipe | StageRecipe]) -> _Alternatives:
    """Require exactly one of these upstream recipes."""
    if not recipes or len(recipes) == 1:
        raise InvalidPackage("one_of requires at least two input recipes")
    return _Alternatives(recipes)


class StageRecipe(PackageRecipe):
    """A flow binds a stage key and naming rule. Projects supply input versions."""

    inputs: ClassVar[tuple[type[ComponentRecipe | StageRecipe] | _Alternatives, ...]] = ()
    result: ClassVar[type[StagePackage]]
    component: ClassVar[str] = ""
    stage: ClassVar[str] = ""
    schema_version: ClassVar[str | None] = None
    primary_stage: ClassVar[str] = "primary"
    upstream: ClassVar[Mapping[str, str]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if hasattr(cls, "result"):
            if "stage" in vars(cls) or "schema_version" in vars(cls):
                raise InvalidPackage("Declare stage and schema_version on the result package only")
            cls.stage = cls.result.stage
            cls.schema_version = cls.result.schema_version

    @classmethod
    def input_types(cls) -> tuple[dict[str, type[ComponentRecipe | StageRecipe]], ...]:
        """Map each required input slot to its permitted recipe types."""
        groups = []
        seen: set[str] = set()
        for item in cls.inputs:
            choices = item.recipes if isinstance(item, _Alternatives) else (item,)
            group = {}
            for recipe in choices:
                name = stage_key(
                    recipe.stage if issubclass(recipe, StageRecipe) else cls.primary_stage
                )
                if not name or name in seen:
                    raise InvalidPackage(f"Duplicate or empty input {name!r} for {cls.stage}")
                seen.add(name)
                group[name] = recipe
            groups.append(group)
        return tuple(groups)

    @classmethod
    def bind_inputs(
        cls, upstream: Mapping[str, object]
    ) -> dict[str, type[ComponentRecipe | StageRecipe]]:
        """Match one declared recipe per slot to the project's selected inputs."""
        groups = cls.input_types()
        validate_inputs(
            stage_key(cls.stage), tuple(tuple(group) for group in groups), upstream.keys()
        )
        return {key: recipe for group in groups for key, recipe in group.items() if key in upstream}

    @staticmethod
    def package_name(component: str, stage: str) -> str:
        """Override once per flow and use the same rule for result selection."""
        return component + "-" + stage

    def _prepare_recipe(self) -> None:
        super()._prepare_recipe()
        if self.inputs:
            self.bind_inputs(self.upstream)
        self.name, self.version, self.upstream_refs = stage_references(self)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        record.component = self.component
        record.stage = self.stage
        record.schema_version = self.schema_version
        record.upstream = self.upstream_refs
        return record
