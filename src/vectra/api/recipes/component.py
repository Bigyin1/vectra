"""Primary releases and constraints on dependency implementations."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.publication.inputs import PackageInput
from ..records import JSON, ComponentKind, Ref
from .package import PackageRecipe

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..catalog import Catalog
    from .stage import StageRecipe


class ComponentRecipe(PackageRecipe):
    """Primary component that owns the optional lock of its dependencies' stages."""

    component_kind: ClassVar[ComponentKind | None] = None
    stage_constraints: ClassVar[Mapping[str, Mapping[str, str]]] = {}
    final_stage: ClassVar[str] = ""

    @classmethod
    def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
        """Return the recipe types available for this component, including side stages."""
        return ()

    @staticmethod
    def _component_refs(graph: Graph) -> tuple[Ref, ...]:
        """Components visible to tools working on this primary."""
        return tuple(record.ref for record in graph.dependencies() if record.is_primary)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        record.primary = True
        record.component_kind = self.component_kind
        record.stage_constraints = self.stage_constraints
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
