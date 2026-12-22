"""One materialization cache for all views of a resolved host graph."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from functools import cache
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
