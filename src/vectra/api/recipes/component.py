"""Primary releases and requests for dependency results."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.inputs import PackageInput
from ..._internal.stages.component import stage_map
from ..errors import InvalidPackage
from .stage import StageRecipe

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..catalog import Catalog
    from ..runtime import Stage, StageContext


class ComponentRecipe(StageRecipe):
    """Primary component that owns the optional lock of its dependencies' stages."""

    final_stage: ClassVar[Stage | None] = None
    component_results: ClassVar[Mapping[str, Mapping[Stage, str]]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if "primary_stage" in vars(cls):
            raise InvalidPackage("Set definition on the component recipe to declare its stage")
        if not hasattr(cls, "definition"):
            from ..records import Record
            from ..runtime import Stage, StageContext

            cls.definition = Stage("identity", Record, StageContext)

        cls._validate_final_stage()

    @classmethod
    def _validate_final_stage(cls) -> None:
        final = cls.final_stage
        if final is None or final is cls.definition:
            return
        from ..runtime import Stage

        if not isinstance(final, Stage):
            raise InvalidPackage("Declare a single Stage as final_stage")
        if final.name == cls.definition.name:
            raise InvalidPackage("A distinct final stage cannot reuse the primary name")
        if final._schema_version() is None:
            raise InvalidPackage("A downstream final stage requires a typed Package")

    @staticmethod
    def package_name(component: str, stage: str) -> str:
        """Use the same package naming policy for production and selection."""
        return component + "-" + stage

    def _bind_stage(self) -> None:
        if self.upstream:
            raise InvalidPackage("A primary stage cannot have upstream inputs")

    def _identify_stage(self, record: PackageInput) -> None:
        record.primary = True
        record.component_results = self._requested_results()

    @classmethod
    def _requested_results(cls) -> dict[str, dict[str, str]]:
        """Normalize stage descriptors to the names stored in published metadata."""
        from ..package import Package

        result = {}
        for name, stages in cls.component_results.items():
            if not stages:
                raise InvalidPackage(f"Specify at least one result for {name}")
            definitions = stage_map(stages, f"result for {name}")
            if any(not issubclass(stage.result, Package) for stage in stages):
                raise InvalidPackage(f"Expected downstream stages in component_results for {name}")
            result[name] = {key: stages[stage] for key, stage in definitions.items()}
        return result

    @property
    def stage_lockfile(self) -> Path:
        return Path(self.recipe_folder) / "components.lock"

    def _primary_graph(self, context: StageContext, record: PackageInput) -> Graph | None:
        from ..._internal.stages import StageLock

        snapshot = StageLock._load_if_present(self.stage_lockfile)
        if not record.component_results and snapshot is None:
            return context.graph if self._references else None
        plan = context._stage_plan
        if snapshot is not None:
            plan.validate_snapshot(context.catalog, snapshot)
            record.stage_lock = snapshot
        return context.graph

    def lock_components(
        self,
        catalog: Catalog,
        *,
        update: bool = False,
        refresh: bool = False,
        component: str | None = None,
    ) -> Path:
        """Freeze results, fill missing requests or explicitly refresh a selection."""

        plan = catalog.context(self)._stage_plan
        lock = plan.freeze(catalog, update=update, refresh=refresh, component=component)
        path = self.stage_lockfile
        if update or refresh or not path.exists():
            lock.save(path)
        return path
