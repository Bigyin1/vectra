"""Find stored Conan recipes and fetch their files."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..api.errors import Conflict, InvalidPackage, NotFound
from ..api.records import Record, Ref
from .dependency_graph import Graph
from .graph import ResolvedConanGraph
from .recipe import StoredRecipe

if TYPE_CHECKING:
    from ..api.catalog import Catalog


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
        if self.ref.revision is None:
            versions = self._client.index(f"{reference}*#latest").get(reference)
            if versions is None or not versions.revisions:
                raise NotFound(self.ref)
            reference = f"{reference}#{next(iter(versions.revisions))}"
        return StoredRecipe(self._client.download_recipe(reference), reference=reference)

    def get(self, *, with_sources: bool = False) -> Record:
        if self._client.editable(str(self.ref)) is not None:
            resolved = Graph(self._catalog, self.ref)
            return (
                resolved.get_with_sources((self.ref,))
                if with_sources
                else resolved.get((self.ref,))
            )[0]
        recipe = self.recipe()
        fetch_source = with_sources and recipe.has_source
        if not recipe.record._packaged_names and not fetch_source:
            return recipe.record._with_contents()
        installed = ResolvedConanGraph(
            self._client.install((recipe.reference,), {recipe.reference: fetch_source})
        )
        if recipe.reference in installed.editable_references:
            raise Conflict("Workspace changed; resolve the project again")
        return recipe.installed(installed.package(recipe.record.ref), with_sources=fetch_source)
