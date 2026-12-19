"""Primary releases and requests for dependency results."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.inputs import PackageInput
from ..errors import InvalidPackage
from ..records import JSON, ComponentKind, Ref
from ..stages.component import stage_key
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..catalog import Catalog
    from ..runtime import Stage


class ComponentRecipe(PackageRecipe):
    """Primary component that owns the optional lock of its dependencies' stages."""

    component_kind: ClassVar[ComponentKind | None] = None
    component_results: ClassVar[Mapping[str, Mapping[Stage | str, str]]] = {}
    primary_stage: ClassVar[Stage]
    stages: ClassVar[tuple[Stage, ...]] = ()

    @classmethod
    def producers(cls) -> tuple[Stage, ...]:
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
        record = super()._publication_input(payload)
        record.primary = True
        record.component_kind = self.component_kind
        record.component_results = self.requested_results()
        return record

    @classmethod
    def requested_results(cls) -> dict[str, dict[str, str]]:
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

    def stage_inputs(self, catalog: Catalog) -> dict[Ref, str]:
        """Primary dependencies and package IDs, without fetching artifacts."""
        graph = self._resolve(catalog)
        return {
            item.ref: graph.package_id(item.ref)
            for item in graph.records
            if item.is_primary and item.ref != graph.root_ref
        }
