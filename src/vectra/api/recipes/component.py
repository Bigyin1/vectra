"""Primary releases and constraints on dependency implementations."""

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
    stage_constraints: ClassVar[Mapping[str, Mapping[str, str]]] = {}
    primary_stage: ClassVar[Stage]
    stages: ClassVar[tuple[Stage, ...]] = ()
    final_stages: ClassVar[tuple[Stage, ...]] = ()
    dependency_finals: ClassVar[Mapping[str, Stage | str]] = {}

    @classmethod
    def producers(cls) -> tuple[Stage, ...]:
        """Return all producers that a project can explicitly reference."""
        if not hasattr(cls, "primary_stage"):
            raise InvalidPackage(f"Missing primary_stage on {cls.__name__}")
        stages = (cls.primary_stage, *cls.stages)
        if len({s.name for s in stages}) != len(stages):
            raise InvalidPackage(f"Duplicate stage in {cls.__name__}")
        if set(cls.final_stages) - set(cls.stages):
            raise InvalidPackage(f"Unknown final stage in {cls.__name__}")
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
        record.stage_constraints = self.stage_constraints
        record.dependency_finals = {
            name: stage_key(stage) for name, stage in self.dependency_finals.items()
        }
        return record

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
