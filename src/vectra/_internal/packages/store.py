"""One materialization cache for all views of a resolved host graph."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from functools import cache
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan import lockfile as locks
from ..conan.graph import ResolvedConanGraph
from ..conan.types import resolved_options
from .recipe import StoredRecipe

if TYPE_CHECKING:
    from pathlib import Path

    from ..conan.client import ConanClient


class PackageStore:
    """Fetch exact archives or batch a Conan install including source checkouts."""

    def __init__(
        self,
        client: ConanClient,
        graph: ResolvedConanGraph,
        recipes: Mapping[str, StoredRecipe],
        lockfile: Path | None,
    ) -> None:
        self._client = client
        self.resolved = graph
        self._recipes = recipes
        self._lockfile = lockfile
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
        recipe = self._recipes[selected._logical]
        if selected not in self._fetched:
            if recipe.needs_archive:
                binary = self.resolved.package(selected).pref.repr_notime()
                record = recipe.fetch_binary(self._client, binary)
            else:
                record = recipe.record._with_contents(binary_ref=recipe.record.binary_ref)
            self._fetched[selected] = record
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
        if required:
            self._fetched.update(
                (record.ref, record) for record in self._install(required, sources)
            )

    def _install(self, recipes: list[StoredRecipe], checkouts: set[Ref]) -> tuple[Record, ...]:
        # CLI option patterns apply to all nodes of the same name, even private ones.
        variants = self.resolved.private_variants(tuple(r.record.ref for r in recipes))
        shared = []
        installed: list[Record] = []
        for recipe in recipes:
            ref = recipe.record.ref
            if ref.package_name not in variants:
                shared.append(recipe)
            elif ref in checkouts and recipe.has_source:
                installed.extend(self._install_batch([recipe], checkouts))
            else:
                installed.append(self.artifact(ref))
        if shared:
            installed.extend(self._install_batch(shared, checkouts))
        return tuple(installed)

    def _install_batch(
        self, recipes: list[StoredRecipe], checkouts: set[Ref]
    ) -> tuple[Record, ...]:
        selected = {recipe.record.ref for recipe in recipes if recipe.has_source} & checkouts
        sources = {str(ref): ref in selected for ref in self.resolved.nodes}
        requires = tuple(recipe.reference for recipe in recipes)
        options = self.resolved.install_options(tuple(r.record.ref for r in recipes))
        with locks.install_lockfile(self.resolved.native, self._lockfile) as lockfile:
            native = self._client.install(requires, sources, lockfile=lockfile, options=options)
        installed = ResolvedConanGraph(native)
        self._check_install(installed, recipes)
        return tuple(
            recipe.installed(
                installed.package(recipe.record.ref),
                with_sources=recipe.record.ref in selected,
            )
            for recipe in recipes
        )

    def _check_install(self, installed: ResolvedConanGraph, recipes: list[StoredRecipe]) -> None:
        references = installed.nodes.keys()
        if installed.editable_references != self.resolved.editable_references & references:
            raise Conflict("Workspace changed; resolve the project again")
        requested = {recipe.record.ref for recipe in recipes}
        if not requested <= references <= self.resolved.nodes.keys():
            raise Conflict("Installed dependencies differ from the resolved graph")
        if any(
            installed.package(ref).pref.package_id != self.resolved.package(ref).pref.package_id
            for ref in requested
        ):
            raise Conflict("Installed package IDs differ from the resolved graph")
        if any(
            resolved_options(installed.package(ref)) != resolved_options(self.resolved.package(ref))
            for ref in requested
        ):
            raise Conflict("Installed Conan options differ from the resolved graph")
