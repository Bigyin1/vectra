"""Primary releases and requests for dependency results."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.inputs import PackageInput
from ..._internal.stages.component import stage_key
from ..errors import InvalidPackage
from ..records import JSON, Ref
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..catalog import Catalog
    from ..runtime import Stage


class ComponentRecipe(PackageRecipe):
    """Primary component that owns the optional lock of its dependencies' stages."""

    component_results: ClassVar[Mapping[str, Mapping[Stage | str, str]]] = {}
    primary_stage: ClassVar[Stage]
    stages: ClassVar[tuple[Stage, ...]] = ()

    @classmethod
    def _producers(cls) -> tuple[Stage, ...]:
        """Return all producers that a project can explicitly reference."""
        if not hasattr(cls, "primary_stage"):
            raise InvalidPackage(f"Missing primary_stage on {cls.__name__}")
        stages = (cls.primary_stage, *cls.stages)
        if len({s.name for s in stages}) != len(stages):
            raise InvalidPackage(f"Duplicate stage in {cls.__name__}")
        return stages

    @staticmethod
    def package_name(component: str, stage: str) -> str:
        """Use the same package naming policy for production and selection."""
        return component + "-" + stage

    @staticmethod
    def _component_refs(graph: Graph) -> tuple[Ref, ...]:
        """Components visible to tools working on this primary."""
        return tuple(record.ref for record in graph.dependencies() if record.is_primary)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        from ..._internal.packages.metadata import result_schema
        from ..package import Package
        from ..runtime.outputs import StagePackage

        record = super()._publication_input(payload)
        record.primary = True
        if hasattr(self, "primary_stage") and issubclass(self.primary_stage.result, Package):
            result = self.primary_stage.result
            if issubclass(result, StagePackage):
                raise InvalidPackage("A primary result cannot be a StagePackage")
            record.schema_version = result_schema(
                getattr(result, "schema_version", None), result.__name__
            )
        record.component_results = self._requested_results()
        return record

    @classmethod
    def _requested_results(cls) -> dict[str, dict[str, str]]:
        """Normalize stage descriptors to the names stored in published metadata."""
        result = {}
        for name, stages in cls.component_results.items():
            if not stages:
                raise InvalidPackage(f"Specify at least one result for {name}")
            result[name] = {stage_key(key): version for key, version in stages.items()}
            if len(result[name]) != len(stages):
                raise InvalidPackage(f"Duplicate result for {name}")
        return result

    @property
    def stage_lockfile(self) -> Path:
        return Path(self.recipe_folder) / "components.lock"

    def _publication_graph(self, catalog: Catalog, record: PackageInput) -> Graph | None:
        from ..._internal.stages import StageLock

        snapshot = StageLock._load_if_present(self.stage_lockfile)
        if not record.component_results and snapshot is None:
            return super()._publication_graph(catalog, record)
        context = catalog.context(self)
        plan = context._stage_plan
        if snapshot is not None:
            plan.validate_snapshot(catalog, snapshot)
            record.stage_lock = snapshot
        return context._graph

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
