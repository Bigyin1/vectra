"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from copy import copy
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, cast

from ...api.errors import Conflict, InvalidPackage
from ...api.package import Package
from ...api.records import Record, Ref
from ..conan import lockfile as locks
from ..conan.graph import ResolvedConanGraph
from ..conan.types import InputScope, NativePackage, resolved_options
from .recipe import StoredRecipe

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ...api.runtime import Context
    from ..publication.hooks import ConanHooks, Pin


log = logging.getLogger(__name__)


def _graph_recipes(graph: ResolvedConanGraph) -> dict[str, StoredRecipe]:
    """Read each resolved recipe's Vectra record in Conan dependency order."""
    recipes = {}
    for ref, node in graph.nodes.items():
        package = node.conanfile
        if package.recipe_folder is None:
            raise InvalidPackage(f"Conan did not provide the recipe directory for {ref}")
        recipes[ref._logical] = StoredRecipe(
            Path(package.recipe_folder),
            reference=str(ref),
            conan_data=package.conan_data or {},
            is_editable=node.recipe == "Editable",
        )
    return recipes


class Graph:
    """One Conan resolution and the artifacts fetched from it."""

    def __init__(
        self,
        catalog: Catalog,
        ref: Ref,
        *,
        lockfile: Path | None = None,
        recipe_file: Path | None = None,
        dev: bool = False,
    ) -> None:
        lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        client = catalog._client
        started = perf_counter()
        log.info("Resolving Conan dependencies for %s", ref)
        if recipe_file is None:
            update = ref.revision is None and lockfile is None and client.remote is not None
            graph = client.graph(requires=(str(ref),), lockfile=lockfile, update=update)
            (root,) = graph.root.conanfile.dependencies.direct_host.values()
            ref = Ref(root.ref.repr_notime())
        else:
            graph = client.graph(recipe_file, lockfile=lockfile, dev=dev)
        self._dev = dev
        self._initialize(
            catalog,
            ref,
            ResolvedConanGraph(graph),
            lockfile=lockfile,
            working=recipe_file is not None,
        )

        if log.isEnabledFor(logging.INFO):
            dependencies = [recipe for recipe in self._recipes.values() if recipe.record.ref != ref]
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
        self._readers: dict[str, type[Package]] = {}
        self._client = catalog._client
        self._lockfile = lockfile
        self._resolved = native
        self.root_ref = ref
        self._working = working
        self._recipes = _graph_recipes(native)
        inputs = getattr(self.loaded_recipe(ref), "_inputs", {}) if working else {}
        self._direct_readers: dict[str, type[Package]] = {
            name: item.result for name, item in inputs.items()
        }
        if working:
            native.validate_root(ref)
        self._fetched = {
            ref: self._recipes[ref._logical].installed(native.package(ref), with_sources=True)
            for ref in native.editable_references
        }
        if not self._fetched:
            return

        cache_directory = self._client.cache_directory
        if any(
            record.source is not None and record.source.is_relative_to(cache_directory)
            for record in self._fetched.values()
        ):
            raise InvalidPackage("Working package sources point into package storage")

    @staticmethod
    def from_context(context: Context) -> Graph:
        """Reuse the tool's lazy Conan resolution and downloaded files in an extension."""
        return context._graph

    def with_readers(self, readers: tuple[type[Package], ...]) -> Graph:
        """Use query-local defaults for formats without an explicit input reader."""
        if not readers:
            return self
        defaults: dict[str, type[Package]] = {}
        for reader in readers:
            schema_id, _ = reader._schema()
            if schema_id in defaults:
                raise InvalidPackage(f"Multiple readers for {schema_id!r}")
            defaults[schema_id] = reader
        view = copy(self)
        view._readers = self._readers | defaults
        return view

    def for_package(self, package: Package | Ref) -> Graph:
        """Scope the graph to one package, preserving its reader and the shared files."""
        if isinstance(package, Package):
            root = self.resolve_ref(package.ref)
            reader = type(package)
            reader._check_input(self.info(root))
        else:
            root = self.resolve_ref(package)
            reader = self.reader(root)
        # A restriction of the existing topological order keeps independent inputs stable.
        visible = {item.ref._logical for item in self.walk((root,))}
        view = copy(self)
        view.root_ref = root
        view._direct_readers = {root.package_name: reader}
        view._working = False
        view._recipes = {key: recipe for key, recipe in self._recipes.items() if key in visible}
        return view

    @property
    def record(self) -> Record:
        return self.info(self.root_ref)

    @property
    def records(self) -> tuple[Record, ...]:
        return tuple(self.info(ref) for ref in sorted(self.topological_refs))

    def info(self, ref: Ref) -> Record:
        return self._recipe(ref).record

    def reader(self, ref: Ref) -> type[Package]:
        """Resolve the consumer's declaration or its default reader for this format."""
        if self._working and ref == self.root_ref:
            return getattr(self.loaded_recipe(ref), "result", Package)
        schema_id = self.info(ref).schema_id
        if reader := self._direct_readers.get(ref.package_name):
            return reader
        return self._readers.get(schema_id, Package) if schema_id else Package

    def loaded_recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        if self._working and ref == self.root_ref:
            return self._resolved.native.root.conanfile
        return self._resolved.package(self.resolve_ref(ref))

    def package_id(self, ref: Ref) -> str:
        return self.loaded_recipe(ref).pref.package_id

    def _inherited_pins(self) -> tuple[Pin, ...]:
        if not self._working:
            return ()
        return cast("ConanHooks", self.loaded_recipe(self.root_ref))._inherited

    def _check_publication_binaries(self) -> None:
        """Reject unavailable archives without downloading the resolved packages."""
        for ref, node in self._resolved.nodes.items():
            if node.binary == "Missing" and self._recipe(ref).bundled_files:
                raise InvalidPackage(
                    f"Cannot publish {self.root_ref}. Missing Conan binary for "
                    f"{ref}:{node.pref.package_id} with options {self.options(ref)}. "
                    "Publish this configuration or change the selected profile and options."
                )

    def _build_history(self, ref: Ref, *, direct: bool = False) -> tuple[str, ...]:
        data = self.loaded_recipe(ref).conan_data or {}
        key = "direct_build_inputs" if direct else "built_with"
        return tuple(cast(Iterable[str], data.get(key, ())))

    def _build_key(self, ref: Ref) -> str:
        return f"{self.resolve_ref(ref)}:{self.package_id(ref)}"

    def _built_from(self, result: Ref, source: Ref, *, direct: bool) -> bool:
        history = self._build_history(result, direct=direct)
        if source._logical in self._recipes:
            if source.revision and self.resolve_ref(source.without_revision()) != source:
                return False
            return self._build_key(source) in history
        if not source.revision:
            raise InvalidPackage(
                f"Specify an exact revision for {source} outside the resolved graph"
            )
        return any(key.partition(":")[0] == str(source) for key in history)

    def options(self, ref: Ref) -> dict[str, str]:
        """Read the selected configuration for the project or a dependency."""
        return resolved_options(self.loaded_recipe(ref))

    def recipe_source_directory(self, record: Record) -> Path:
        """Locate the published recipe within its checkout or use its editable directory."""
        if record.source is None:
            raise InvalidPackage(f"Package has no source checkout: {record.ref}")
        if record.is_editable:
            return record.source.resolve()
        return self._recipe(record.ref).repository.recipe_directory(record.source)

    def dependencies(
        self, ref: Ref | None = None, *, scope: InputScope | None = None
    ) -> tuple[Record, ...]:
        """Get direct inputs. Scoped queries preserve the flow's declaration order."""
        target = self.root_ref if ref is None else ref
        package = self.loaded_recipe(target)
        root = self._working and target == self.root_ref
        if scope == "dev" and not (root and self._dev):
            return ()
        selected = {
            item.ref.name: Ref(item.ref.repr_notime())
            for item in package.dependencies.direct_host.values()
        }
        inputs = getattr(package, "_inputs", {})
        if not root and inputs:
            # Editable packages only expose their runtime inputs.
            selected = {
                name: selected[name]
                for name, item in inputs.items()
                if item.scope == "runtime" and name in selected
            }
        if scope is None or (scope == "runtime" and not inputs):
            return tuple(self.info(key) for key in sorted(selected.values()))
        return tuple(
            self.info(selected[name])
            for name, item in inputs.items()
            if item.scope == scope and name in selected
        )

    def walk(
        self,
        roots: Iterable[Ref],
        *,
        select: Callable[[Record], bool] | None = None,
        stop_at: Callable[[Record], bool] | None = None,
    ) -> tuple[Record, ...]:
        """Follow reachable edges in consumer order, then return dependencies first."""
        visible = {self.resolve_ref(ref) for ref in roots}
        result = []
        for ref in self.consumers_first:
            if ref not in visible:
                continue
            record = self.info(ref)
            if select is None or select(record):
                result.append(record)
            if stop_at is not None and stop_at(record):
                continue
            visible.update(child.ref for child in self.dependencies(ref))
        return tuple(reversed(result))

    @property
    def consumers_first(self) -> tuple[Ref, ...]:
        return tuple(dict.fromkeys((self.root_ref, *reversed(self.topological_refs))))

    @property
    def topological_refs(self) -> tuple[Ref, ...]:
        """Keep Conan's dependency order for fetchable packages."""
        return tuple(recipe.record.ref for recipe in self._recipes.values())

    def artifact(self, ref: Ref | None = None) -> Record:
        recipe = self._recipe(self.root_ref if ref is None else ref)
        selected = recipe.record.ref
        if selected not in self._fetched:
            if recipe.bundled_files:
                binary = self._resolved.package(selected).pref.repr_notime()
                record = recipe.fetch_binary(self._client, binary)
            else:
                record = recipe.record._with_contents()
            self._fetched[selected] = record
        return self._fetched[selected]

    def get(
        self, refs: tuple[Ref, ...] | None = None, *, with_sources: bool = False
    ) -> tuple[Record, ...]:
        """Install each requested package once, batching any required source checkouts."""
        selected = (
            self.topological_refs
            if refs is None
            else tuple(dict.fromkeys(map(self.resolve_ref, refs)))
        )
        self._fetch(selected, set(selected) if with_sources else set())
        return tuple(self.artifact(ref) for ref in selected)

    def _fetch(self, selected: Iterable[Ref], sources: set[Ref]) -> None:
        """Batch already resolved inputs with the source policy of each result class."""
        required = []
        for ref in selected:
            recipe = self._recipes[ref._logical]
            cached = self._fetched.get(ref)
            needs_source = ref in sources and recipe.has_source
            if cached is not None and (not needs_source or cached.source is not None):
                continue
            if recipe.bundled_files or needs_source:
                required.append(recipe)
        if required:
            self._fetched.update(
                (record.ref, record) for record in self._install(required, sources)
            )

    def resolve_ref(self, ref: Ref) -> Ref:
        """Match a requested reference against this graph's fixed revision selection."""
        return self._recipe(ref).record.ref

    def _recipe(self, ref: Ref) -> StoredRecipe:
        recipe = self._recipes.get(ref._logical)
        if recipe is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and recipe.record.ref != ref:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return recipe

    def _install(self, recipes: list[StoredRecipe], checkouts: set[Ref]) -> tuple[Record, ...]:
        selected = {recipe.record.ref for recipe in recipes if recipe.has_source} & checkouts
        sources = {str(ref): ref in selected for ref in self.topological_refs}
        requires = tuple(recipe.reference for recipe in recipes)
        with locks.install_lockfile(self._resolved.native, self._lockfile) as lockfile:
            native = self._client.install(
                requires, sources, lockfile=lockfile, options=self._resolved.install_options
            )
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
        if installed.editable_references != self._resolved.editable_references & references:
            raise Conflict("Workspace changed; resolve the project again")
        requested = {recipe.record.ref for recipe in recipes}
        if not requested <= references <= self._resolved.nodes.keys():
            raise Conflict("Installed dependencies differ from the resolved graph")
        if any(installed.package(ref).pref.package_id != self.package_id(ref) for ref in requested):
            raise Conflict("Installed package IDs differ from the resolved graph")
        if not set(installed.install_options).issubset(self._resolved.install_options):
            raise Conflict("Installed Conan options differ from the resolved graph")
