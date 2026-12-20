"""Bind a stage to one component release and its concrete inputs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.declarations import stage_references
from ..._internal.publication.inputs import PackageInput, publication_for
from ..._internal.stages.component import requested_results, stage_map
from ..errors import InvalidPackage
from ..records import JSON
from .component import Component
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..runtime import Stage


class StageRecipe(PackageRecipe):
    """Bind a component to its primary by default or select another stage explicitly."""

    stage: ClassVar[Stage]
    component_type: ClassVar[Component]
    component: ClassVar[str] = ""
    upstream: ClassVar[Mapping[Stage, str]] = {}
    component_results: ClassVar[Mapping[str, Mapping[Stage, str]]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        from ..runtime import Stage

        if "stage" in vars(cls) and not isinstance(cls.stage, Stage):
            raise InvalidPackage("Declare a Stage object on the recipe")
        if "schema_version" in vars(cls):
            raise InvalidPackage("Declare schema_version on the result package only")
        if "component_type" in vars(cls):
            if not isinstance(cls.component_type, Component):
                raise InvalidPackage("Declare a Component object as component_type")
            if "stage" not in vars(cls):
                cls.stage = cls.component_type.primary

    @property
    def is_primary(self) -> bool:
        """The flow assigns the primary role by selecting the stage itself."""
        return self.stage is self.component_type.primary

    @classmethod
    def _bind_inputs(cls, upstream: Mapping[Stage, object]) -> None:
        parents = stage_map(upstream, "upstream")
        primary = cls.component_type.primary
        if cls.stage.name in parents or cls.stage.name == primary.name:
            raise InvalidPackage(f"Duplicate stage {cls.stage.name!r} in upstream or primary")
        if primary.name in parents:
            parents[primary.name]._check_result_type(primary.result)

    def _prepare_recipe(self) -> None:
        if not hasattr(self, "component_type"):
            raise InvalidPackage("A stage recipe needs a component_type")
        if self.is_primary:
            if self.upstream:
                raise InvalidPackage("A primary stage cannot have upstream inputs")
            if self.component:
                raise InvalidPackage("Use name to identify a primary package")
            return
        if self.component_results:
            raise InvalidPackage("Only a primary stage can declare component_results")
        self._bind_inputs(self.upstream)
        self.name, self.version, self.upstream_refs = stage_references(self)

    def layout(self) -> None:
        """Put local transformation results in the resolved configuration's build folder."""
        super().layout()
        if self.stage.run is None or self.info is None:
            return
        self.cpp.package.resdirs = ["artifacts"]
        # export-pkg runs package() directly from its temporary output folder.
        if publication_for(Path(self.recipe_folder)) is None:
            self.folders.build = f".build/{self.pref.package_id}"
            self.cpp.build.resdirs = ["."]

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        if self.stage._requires_sources:
            record.source = Path(self.recipe_folder)
        record.schema_version = self.stage._schema_version()
        if self.is_primary:
            record.primary = True
            record.component_results = requested_results(self.component_results)
        else:
            record.component = self.component
            record.stage = self.stage.name
            record.upstream = self.upstream_refs
        return record

    @property
    def stage_lockfile(self) -> Path:
        if not self.is_primary:
            raise InvalidPackage("Only a primary stage can own components.lock")
        return Path(self.recipe_folder) / "components.lock"

    def lock_components(
        self,
        catalog: Catalog,
        *,
        update: bool = False,
        refresh: bool = False,
        component: str | None = None,
    ) -> Path:
        """Freeze results, fill missing requests or explicitly refresh a selection."""
        path = self.stage_lockfile
        plan = catalog.context(self)._stage_plan
        lock = plan.freeze(catalog, update=update, refresh=refresh, component=component)
        if update or refresh or not path.exists():
            lock.save(path)
        return path
