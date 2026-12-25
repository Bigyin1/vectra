"""Find stored Conan recipes and fetch their files."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..conan import registry, workspace
from ..conan.graph import host_nodes, validate_graph
from ..errors import Conflict, InvalidPackage, NotFound
from .graph import Dependency
from .recipe import StoredRecipe
from .records import Record, Ref

if TYPE_CHECKING:
    from .catalog import Catalog


class StoredPackage:
    """Look up one package in the Conan registry or active workspace."""

    def __init__(self, catalog: Catalog, ref: Ref) -> None:
        if not isinstance(ref, Ref):
            raise InvalidPackage("This operation requires a Ref with an exact version")
        self.ref = ref
        self._catalog = catalog
        self._client = catalog._client

    def recipe(self) -> StoredRecipe:
        reference = str(self.ref)
        if self.ref.revision is not None:
            return self._load_recipe(reference)
        revisions = registry.list_packages(self._client, f"{reference}#*")
        multiple = len(revisions) > 1
        candidates = (
            registry.list_packages(self._client, f"{reference}#latest") if multiple else revisions
        )
        if not candidates:
            raise NotFound(self.ref)
        recipe = self._load_recipe(next(iter(candidates)))
        if multiple and not recipe.record._allows_recipe_revisions:
            raise Conflict(f"Multiple published recipe revisions for {self.ref}")
        return recipe

    def _load_recipe(self, reference: str) -> StoredRecipe:
        return StoredRecipe(self._client.download_recipe(reference), reference=reference)

    def get(self, *, with_sources: bool = False) -> Record:
        if workspace.is_editable(self._client, self.ref._logical):
            graph = self._client.graph(requires=(str(self.ref),))
            validate_graph(graph)
            ((_, node),) = host_nodes(graph, direct=True)
            return Dependency.load(self._catalog, node, installed=False).record
        recipe = self.recipe()
        fetch_source = with_sources and recipe.has_source
        if not recipe.record.artifacts.packaged and not fetch_source:
            return recipe.record.with_contents()
        graph = self._client.install(requires=(recipe.reference,), sources=fetch_source)
        validate_graph(graph)
        ((_, node),) = host_nodes(graph, direct=True)
        if node.recipe == "Editable":
            raise Conflict("Workspace changed; resolve the project again")
        if node.conanfile.ref.repr_notime() != recipe.reference:
            raise InvalidPackage(f"Conan selected a different revision for {recipe.reference}")
        return recipe.installed(
            node.conanfile, source_client=self._client if fetch_source else None
        )
