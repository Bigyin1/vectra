"""Typed inputs and results of a flow stage."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar, TypeVar

from ..._internal.publication.declarations import stage_references
from ..._internal.publication.inputs import PackageInput
from ..errors import InvalidPackage
from ..records import JSON
from ..stages.component import stage_key, validate_inputs
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..runtime import Stage
    from .component import ComponentRecipe


Key = TypeVar("Key", bound="Stage | str")


class StageRecipe(PackageRecipe):
    """Bind the flow definition to the project's explicit upstream versions."""

    definition: ClassVar[Stage]
    component_recipe: ClassVar[type[ComponentRecipe]]
    component: ClassVar[str] = ""
    stage: ClassVar[str] = ""
    schema_version: ClassVar[str | None] = None
    primary_stage: ClassVar[str] = "primary"
    upstream: ClassVar[Mapping[Stage | str, str]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if not hasattr(cls, "definition"):
            return
        from ..runtime import StagePackage

        if "stage" in vars(cls) or "schema_version" in vars(cls):
            raise InvalidPackage(
                "Declare identity on the stage and schema on the result package only"
            )
        if not issubclass(cls.definition.result, StagePackage):
            raise InvalidPackage("A downstream result must be a StagePackage")
        cls.stage = cls.definition.name
        cls.schema_version = cls.definition.result.schema_version
        cls.primary_stage = cls.component_recipe.primary_stage.name

    @classmethod
    def bind_inputs(cls, upstream: Mapping[Key, object]) -> dict[str, Stage]:
        """Check the supplied edges before any Conan dependency resolution."""
        producers = cls.component_recipe.producers()
        groups = cls.definition.providers(producers)
        chosen = {stage_key(key) for key in upstream}
        if len(chosen) != len(upstream):
            raise InvalidPackage(f"Duplicate upstream for {cls.stage}")
        validate_inputs(cls.stage, groups, chosen)
        return {stage.name: stage for stage in producers if stage.name in chosen}

    @classmethod
    def package_name(cls, component: str, stage: str) -> str:
        """Override once per flow and use the same rule for result selection."""
        if hasattr(cls, "component_recipe"):
            return cls.component_recipe.package_name(component, stage)
        return component + "-" + stage

    def _prepare_recipe(self) -> None:
        super()._prepare_recipe()
        if hasattr(self, "definition"):
            self.bind_inputs(self.upstream)
        self.name, self.version, self.upstream_refs = stage_references(self)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        record.component = self.component
        record.stage = self.stage
        record.schema_version = self.schema_version
        record.upstream = self.upstream_refs
        return record
