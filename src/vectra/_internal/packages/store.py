"""One materialization cache for all views of a resolved host graph."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from functools import cache, cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from ...api.errors import InvalidPackage
from ...api.records import Record, Ref
from ..conan.graph import ResolvedConanGraph
from .recipe import StoredRecipe

if TYPE_CHECKING:
    from ..conan.client import ConanClient


class PackageStore:
    """Materialize exact archives and source checkouts from a single Conan resolution."""

    def __init__(
        self,
        client: ConanClient,
        graph: ResolvedConanGraph,
        recipes: Mapping[str, StoredRecipe],
    ) -> None:
        self._client = client
        self.resolved = graph
        self._recipes = recipes
        self._build_recipes: dict[Ref, StoredRecipe] = {}
        self._fetched = {
            ref: self._recipes[ref._logical].installed(graph.package(ref), with_sources=True)
            for ref in graph.editable_references
        }
        if not self._fetched:
            return

        cache_directory = self._client.cache_directory
        if any(
            record.source is not None and record.source.is_relative_to(cache_directory)
            for record in self._fetched.values()
        ):
            raise InvalidPackage("Working package sources point into package storage")

    @cached_property
    def host_order(self) -> tuple[Ref, ...]:
        """Conan order including producers whose archives were skipped."""
        return tuple(
            Ref(node.ref.repr_notime())
            for node in self.resolved.native.ordered_iterate()
            if node.ref is not None and node.ref.repr_notime() in self.resolved.hosts
        )

    def build_recipe(self, ref: Ref) -> StoredRecipe:
        """Read metadata for a skipped input only when queried."""
        if ref not in self._build_recipes:
            node = self.resolved.hosts.get(str(ref))
            if node is None or node.conanfile.recipe_folder is None:
                raise InvalidPackage(f"Missing build input in Conan graph: {ref}")
            self._build_recipes[ref] = StoredRecipe(
                Path(node.conanfile.recipe_folder), reference=str(ref), node=node
            )
        return self._build_recipes[ref]

    def artifact(self, selected: Ref) -> Record:
        if selected not in self._fetched:
            self.fetch((selected,), set())
        return self._fetched[selected]

    def loader(self, refs: tuple[Ref, ...], sources: set[Ref]) -> Callable[[Ref], Record]:
        """Defer a grouped fetch until a reader actually asks for its contents."""
        if not sources and len(refs) <= 1:
            return self.artifact

        @cache
        def fetch_once() -> None:
            self.fetch(refs, sources)

        def load(ref: Ref) -> Record:
            fetch_once()
            return self.artifact(ref)

        return load

    def fetch(self, selected: Iterable[Ref], sources: set[Ref]) -> None:
        """Batch already resolved inputs with the source policy of each result class."""
        required = []
        for ref in selected:
            recipe = self._recipes[ref._logical]
            cached = self._fetched.get(ref)
            needs_source = ref in sources and recipe.has_source
            if cached is not None and (not needs_source or cached.source is not None):
                continue
            if recipe.needs_archive or needs_source:
                required.append(recipe)
            else:
                self._fetched[ref] = recipe.record._with_contents()
        if not required:
            return

        archives = {
            r.reference: self.resolved.nodes[r.record.ref] for r in required if r.needs_archive
        }
        checkouts = {r.record.ref for r in required if r.has_source and r.record.ref in sources}
        paths = self._client.materialize(
            self.resolved.native, archives, tuple(self.resolved.package(ref) for ref in checkouts)
        )
        for recipe in required:
            ref = recipe.record.ref
            self._fetched[ref] = recipe.materialized(
                self.resolved.package(ref),
                paths.get(recipe.reference),
                with_sources=ref in checkouts,
            )
