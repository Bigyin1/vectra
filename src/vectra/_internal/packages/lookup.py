"""Find stored Conan recipes and fetch their files."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage, NotFound
from ...api.records import Record, Ref
from ..conan import registry, workspace
from ..conan.graph import ResolvedConanGraph
from .graph import Graph
from .recipe import StoredRecipe

if TYPE_CHECKING:
    from ...api.catalog import Catalog


class MissingRecipe(NotFound):
    """The requested revision has not been published yet."""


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
            raise MissingRecipe(self.ref)
        recipe = self._load_recipe(next(iter(candidates)))
        if multiple and not recipe.record.is_primary:
            raise Conflict(f"Multiple published recipe revisions for {self.ref}")
        return recipe

    def _load_recipe(self, reference: str) -> StoredRecipe:
        return StoredRecipe(self._client.download_recipe(reference), reference=reference)

    def get(self, *, with_sources: bool = False) -> Record:
        if workspace.editable(self._client, str(self.ref)) is not None:
            resolved = Graph(self._catalog, self.ref)
            return resolved.get((self.ref,), with_sources=with_sources)[0]
        return self.install(self.recipe(), with_sources=with_sources)

    def install(
        self, recipe: StoredRecipe, *, with_sources: bool, binary: str | None = None
    ) -> Record:
        """Check the exact binary before exposing a requested Git checkout."""
        fetch_source = with_sources and recipe.has_source
        if not recipe.record._metadata.files and not fetch_source:
            return recipe.record._with_contents()
        installed = ResolvedConanGraph(
            self._client.install(
                (recipe.reference,), {recipe.reference: fetch_source}, pinned=binary is not None
            )
        )
        if recipe.reference in installed.editable_references:
            raise Conflict("Workspace changed; resolve the project again")
        if binary and installed.binary_reference(recipe.record.ref) != binary:
            raise Conflict(f"Installed binary differs from the locked result {binary}")
        return recipe.installed(installed.package(recipe.record.ref), with_sources=fetch_source)

    def result(self, primary_ref: Ref) -> Record:
        recipe = self.recipe()
        if recipe.record.primary_ref != primary_ref:
            raise InvalidPackage(
                f"{self.ref} does not belong to {primary_ref} "
                f"(published primary: {recipe.record.primary_ref})"
            )
        return recipe.fetch_binary(self._client, self.binary(recipe))

    def binary(self, recipe: StoredRecipe) -> str:
        """Select a published binary without retrieving the archive."""
        package_id = "*"
        if recipe.data.get("configurable"):
            graph = ResolvedConanGraph(self._client.graph(requires=(recipe.reference,)))
            package_id = graph.package(recipe.record.ref).pref.package_id
        pattern = f"{recipe.reference}:{package_id}#*"
        binaries = registry.list_packages(self._client, pattern).get(recipe.reference, ())
        if not binaries:
            raise NotFound(f"No published binary for {self.ref}")
        if len(binaries) != 1:
            raise Conflict(f"Multiple published binaries for {self.ref}")
        return binaries[0]
