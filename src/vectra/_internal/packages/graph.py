"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from copy import copy
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan import lockfile as locks
from ..conan.graph import ResolvedConanGraph
from ..conan.types import NativePackage, resolved_options
from ..stages.local import editable_data
from .recipe import StoredRecipe
from .references import from_conan_reference

if TYPE_CHECKING:
    from ...api.catalog import Catalog


def _graph_recipes(graph: ResolvedConanGraph) -> dict[Ref, StoredRecipe]:
    """Read each resolved recipe's Vectra record in Conan dependency order."""
    recipes = {}
    for reference in dict.fromkeys(graph.references):
        ref = from_conan_reference(reference)
        package = graph.package(ref)
        if package.recipe_folder is None:
            raise InvalidPackage(f"Conan did not provide the recipe directory for {ref}")
        editable = reference in graph.editable_references
        data = (
            editable_data(graph.loaded_recipes[reference]) if editable else package.conan_data or {}
        )
        recipes[ref] = StoredRecipe(
            Path(package.recipe_folder),
            reference=reference,
            conan_data=data,
            is_editable=editable,
        )
    return recipes


def _check_upstream(ref: Ref, owner: str | None, key: str, child: Record) -> None:
    if child.is_primary and child.ref.package_name == owner:
        return
    if child.component != owner or child.stage != key:
        raise InvalidPackage(f"{ref} expected {key} of {owner}, got {child.ref}")


class Graph:
    """One Conan resolution and the artifacts fetched from it."""

    def __init__(
        self,
        catalog: Catalog,
        ref: Ref,
        *,
        lockfile: Path | None = None,
        recipe_file: Path | None = None,
    ) -> None:
        lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        client = catalog._client
        log = logging.getLogger(__name__)
        started = perf_counter()
        log.info("Resolving Conan dependencies for %s", ref)
        if recipe_file is None:
            update = ref.revision is None and lockfile is None and client.remote is not None
            native = ResolvedConanGraph(
                client.graph(requires=(str(ref),), lockfile=lockfile, update=update)
            )
            ref = from_conan_reference(native.direct_references[0])
        else:
            native = ResolvedConanGraph(client.graph(recipe_file, lockfile=lockfile))
        self._initialize(catalog, ref, native, lockfile=lockfile, working=recipe_file is not None)

        if log.isEnabledFor(logging.INFO):
            dependencies = [recipe for key, recipe in self._recipes.items() if key != ref]
            workspace = sum(recipe.is_editable for recipe in dependencies)
            log.info(
                "Conan graph resolved in %.1f ms (dependencies=%d, workspace=%d, packaged=%d)",
                (perf_counter() - started) * 1000,
                len(dependencies),
                workspace,
                len(dependencies) - workspace,
            )

    def _initialize(
        self,
        catalog: Catalog,
        ref: Ref,
        native: ResolvedConanGraph,
        *,
        lockfile: Path | None,
        working: bool,
    ) -> None:
        self._client = catalog._client
        self._lockfile = lockfile
        self._native = native
        self.root_ref = ref
        self._working = working
        self._recipes = _graph_recipes(native)
        if working:
            native.validate_root(ref)
        self._resolved_refs = {ref._logical: ref for ref in self._recipes}
        self._validate_stage_graph()
        self._bind_working_stages()
        self._fetched = {
            ref: recipe.installed(native.package(ref), with_sources=True)
            for ref, recipe in self._recipes.items()
            if recipe.is_editable
        }
        if not self._fetched:
            return

        cache_directory = self._client.cache_directory
        if any(
            record.source is not None and record.source.is_relative_to(cache_directory)
            for record in self._fetched.values()
        ):
            raise InvalidPackage("Working package sources point into package storage")

    def _bind_working_stages(self) -> None:
        """Resolve local owners from the upstream edges without inventing published pins."""
        for recipe in self._recipes.values():
            record = recipe.record
            if not recipe.is_editable or record.stage is None:
                continue
            owners = {
                self.info(Ref(value)).primary_ref for value in record._metadata.upstream.values()
            }
            if len(owners) != 1 or None in owners:
                raise InvalidPackage(f"Cannot identify one primary for editable {record.ref}")
            record._working_primary = owners.pop()

    def for_component(self, ref: Ref) -> Graph:
        """Scope lookups to a primary and its Conan inputs, sharing the run's fetched files."""
        root = self.resolve_ref(ref)
        dependencies = self._package(root).dependencies.host.topological_sort
        refs = [from_conan_reference(item.ref.repr_notime()) for item in dependencies.values()]
        view = copy(self)
        view.root_ref = root
        view._working = False
        view._recipes = {key: self._recipes[key] for key in (*refs, root)}
        view._resolved_refs = {key._logical: key for key in view._recipes}
        return view

    def _validate_stage_graph(self) -> None:
        if any(recipe.record.stage for recipe in self._recipes.values()):
            self._validate_stages()
        if self._working:
            self._validate_edges(self.root_ref)

    def _validate_stages(self) -> None:
        # Conan unifies by package name. A custom naming rule might provide
        # two different packages for the same logical stage.
        stages: dict[tuple[str | None, str], Ref] = {}
        for record in self.records:
            if record.stage is not None:
                key = (record.component, record.stage)
                previous = stages.setdefault(key, record.ref)
                if previous != record.ref:
                    raise Conflict(
                        f"Conflicting {record.stage} inputs for {record.component}: "
                        f"{previous} and {record.ref}"
                    )
            self._validate_edges(record.ref)

    def _validate_edges(self, ref: Ref) -> None:
        """Check roles on the resolved graph, including editable stage recipes."""
        data = (self._package(ref).conan_data or {}).get("vectra")
        if not isinstance(data, dict):
            return
        inputs = {Ref(value)._logical: key for key, value in data.get("upstream", {}).items()}
        for child in self.dependencies(ref):
            key = inputs.pop(child.ref._logical, None)
            if key is not None:
                _check_upstream(ref, data.get("component"), key, child)
            elif child.stage is not None:
                raise InvalidPackage(
                    f"{ref} cannot require stage {child.ref} directly. "
                    f"Use the primary {child.component} or declare a same-component upstream."
                )
        if inputs:
            raise InvalidPackage(f"{ref} is missing upstream packages: {sorted(inputs)}")

    @property
    def record(self) -> Record:
        return self.info(self.root_ref)

    @property
    def records(self) -> tuple[Record, ...]:
        return tuple(self._recipes[ref].record for ref in sorted(self._recipes))

    def info(self, ref: Ref) -> Record:
        return self._recipes[self.resolve_ref(ref)].record

    def loaded_recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        return self._native.loaded_recipes[str(self.resolve_ref(ref))]

    def _package(self, ref: Ref) -> NativePackage:
        if self._working and ref == self.root_ref:
            return self._native.native.root.conanfile
        return self._native.package(self.resolve_ref(ref))

    def package_id(self, ref: Ref) -> str:
        return self._package(ref).pref.package_id

    def binary_ref(self, ref: Ref) -> str:
        return self._native.binary_reference(self.resolve_ref(ref))

    def options(self, ref: Ref) -> dict[str, str]:
        """Read the selected configuration for the project or a dependency."""
        return resolved_options(self._package(ref))

    def recipe_source_directory(self, record: Record) -> Path:
        """Locate the published recipe within its checkout or use its editable directory."""
        if record.source is None:
            raise InvalidPackage(f"Package has no source checkout: {record.ref}")
        if record.is_editable:
            return record.source.resolve()
        return self._recipes[record.ref].repository.recipe_directory(record.source)

    def dependencies(self, ref: Ref | None = None) -> tuple[Record, ...]:
        package = self._package(self.root_ref if ref is None else ref)
        return tuple(
            sorted(
                (
                    self.info(from_conan_reference(item.ref.repr_notime()))
                    for item in package.dependencies.direct_host.values()
                ),
                key=lambda record: record.ref,
            )
        )

    def walk(
        self,
        roots: Iterable[Ref],
        *,
        include: Callable[[Record], bool] | None = None,
        stop_at: Callable[[Record], bool] | None = None,
    ) -> tuple[Record, ...]:
        """Follow reachable edges in consumer order, then return dependencies first."""
        visible = {self.resolve_ref(ref) for ref in roots}
        result = []
        for ref in self.consumers_first:
            if ref not in visible:
                continue
            record = self.info(ref)
            if include and not include(record):
                continue
            result.append(record)
            if stop_at and stop_at(record):
                continue
            visible.update(child.ref for child in self.dependencies(ref))
        return tuple(reversed(result))

    @property
    def consumers_first(self) -> tuple[Ref, ...]:
        return tuple(dict.fromkeys((self.root_ref, *reversed(self.topological_refs))))

    @property
    def topological_refs(self) -> tuple[Ref, ...]:
        """Keep Conan's dependency order for fetchable packages."""
        return tuple(self._recipes)

    def artifact(self, ref: Ref | None = None) -> Record:
        selected = self.root_ref if ref is None else self.resolve_ref(ref)
        recipe = self._recipes[selected]
        if selected not in self._fetched:
            if recipe.record._metadata.files:
                binary = self._native.binary_reference(selected)
                record = recipe.fetch_binary(self._client, binary)
            else:
                record = recipe.record._with_contents()
            self._fetched[selected] = record
        return self._fetched[selected]

    def get(
        self, refs: tuple[Ref, ...] | None = None, *, with_sources: bool = False
    ) -> tuple[Record, ...]:
        """Install each requested package once, batching any required source checkouts."""
        if refs is None:
            refs = self.topological_refs
        selected = tuple(dict.fromkeys(self.resolve_ref(ref) for ref in refs))
        ready = {}
        required = []
        for ref in selected:
            cached = self._fetched.get(ref)
            if cached and (not with_sources or not cached.has_source or cached.source is not None):
                continue
            recipe = self._recipes[ref]
            if recipe.record._metadata.files or (with_sources and recipe.has_source):
                required.append(recipe)
            else:
                ready[ref] = recipe.record._with_contents()
        if required:
            ready.update((record.ref, record) for record in self._install(required, with_sources))
        self._fetched.update(ready)
        return tuple(self._fetched[ref] for ref in selected)

    def resolve_ref(self, ref: Ref) -> Ref:
        """Match a requested reference against this graph's fixed revision selection."""
        resolved = self._resolved_refs.get(ref._logical)
        if resolved is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and resolved.revision != ref.revision:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return resolved

    def _install(self, recipes: list[StoredRecipe], with_sources: bool) -> tuple[Record, ...]:
        selected = {recipe.record.ref for recipe in recipes if with_sources and recipe.has_source}
        sources = {str(ref): ref in selected for ref in self._recipes}
        requires = tuple(recipe.reference for recipe in recipes)
        with locks.install_lockfile(self._native.native, self._lockfile) as lockfile:
            native = self._client.install(
                requires, sources, lockfile=lockfile, options=self._native.install_options
            )
        installed = ResolvedConanGraph(native)
        self._check_install(installed, recipes)
        return tuple(
            recipe.installed(
                installed.package(recipe.record.ref),
                with_sources=with_sources and recipe.has_source,
            )
            for recipe in recipes
        )

    def _check_install(self, installed: ResolvedConanGraph, recipes: list[StoredRecipe]) -> None:
        references = set(installed.references)
        if installed.editable_references != self._native.editable_references.intersection(
            references
        ):
            raise Conflict("Workspace changed; resolve the project again")
        if not references.issubset(self._native.references) or not all(
            recipe.reference in references for recipe in recipes
        ):
            raise Conflict("Installed dependencies differ from the resolved graph")
        if not set(installed.install_options).issubset(self._native.install_options):
            raise Conflict("Installed Conan options differ from the resolved graph")
