"""Typed inputs and results of a flow stage."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar, TypeVar

from ..._internal.publication.declarations import stage_references
from ..._internal.publication.inputs import PackageInput
from ..._internal.stages.component import stage_key, validate_inputs
from ..errors import InvalidPackage
from ..records import JSON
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
    upstream: ClassVar[Mapping[Stage | str, str]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if "stage" in vars(cls) or "schema_version" in vars(cls):
            raise InvalidPackage(
                "Declare identity on the stage and schema on the result package only"
            )

    @classmethod
    def _bind_inputs(cls, upstream: Mapping[Key, object]) -> dict[str, Stage]:
        """Check the supplied edges before any Conan dependency resolution."""
        producers = cls.component_recipe._producers()
        groups = cls.definition._providers(producers)
        chosen = {stage_key(key) for key in upstream}
        if len(chosen) != len(upstream):
            raise InvalidPackage(f"Duplicate upstream for {cls.definition.name}")
        validate_inputs(cls.definition.name, groups, chosen)
        return {stage.name: stage for stage in producers if stage.name in chosen}

    def _prepare_recipe(self) -> None:
        super()._prepare_recipe()
        if not hasattr(self, "definition"):
            raise InvalidPackage("A stage recipe needs a Stage definition")
        self._parents = self._bind_inputs(self.upstream)
        self.name, self.version, self.upstream_refs = stage_references(self)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        from ..runtime import StagePackage

        result = self.definition.result
        if not issubclass(result, StagePackage):
            raise InvalidPackage("A downstream result must be a StagePackage")
        record = super()._publication_input(payload)
        record.component = self.component
        record.stage = self.definition.name
        record.schema_version = result.schema_version
        record.upstream = self.upstream_refs
        return record
