"""Typed inputs and results of a flow stage."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.declarations import stage_references
from ..._internal.publication.inputs import PackageInput
from ..._internal.stages.component import stage_map
from ..errors import InvalidPackage
from ..records import JSON
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..runtime import Stage
    from .component import ComponentRecipe


class StageRecipe(PackageRecipe):
    """Bind a stage definition to a project and its concrete inputs."""

    definition: ClassVar[Stage]
    component_recipe: ClassVar[type[ComponentRecipe]]
    component: ClassVar[str] = ""
    upstream: ClassVar[Mapping[Stage, str]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if "stage" in vars(cls) or "schema_version" in vars(cls):
            raise InvalidPackage(
                "Declare identity on the stage and schema on the result package only"
            )

    @classmethod
    def _bind_inputs(cls, upstream: Mapping[Stage, object]) -> dict[str, Stage]:
        """Check the supplied edges before any Conan dependency resolution."""
        from ..package import Package

        parents = stage_map(upstream, "upstream")
        primary = cls.component_recipe.definition
        if cls.definition.name in parents or cls.definition.name == primary.name:
            raise InvalidPackage(f"Duplicate stage {cls.definition.name!r} in upstream or primary")
        if primary.name in parents:
            parents[primary.name]._check_result_type(primary.result)
            parents[primary.name] = primary
        for stage in parents.values():
            if stage is not primary and not issubclass(stage.result, Package):
                raise InvalidPackage(f"Expected a downstream result for {stage.name!r}")
        cls.definition._check_inputs(parents)
        return parents

    def _prepare_recipe(self) -> None:
        super()._prepare_recipe()
        if not hasattr(self, "definition"):
            raise InvalidPackage("A stage recipe needs a Stage definition")
        self._bind_stage()

    def _bind_stage(self) -> None:
        self._bind_inputs(self.upstream)
        self.name, self.version, self.upstream_refs = stage_references(self)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        from pathlib import Path

        record = super()._publication_input(payload)
        if self.definition._requires_sources:
            record.source = Path(self.recipe_folder)
        record.schema_version = self.definition._schema_version()
        self._identify_stage(record)
        return record

    def _identify_stage(self, record: PackageInput) -> None:
        if record.schema_version is None:
            raise InvalidPackage("A downstream result must be a Package")
        record.component = self.component
        record.stage = self.definition.name
        record.upstream = self.upstream_refs
