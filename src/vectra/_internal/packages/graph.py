"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Literal, cast

from frozendict import frozendict

from ...api.errors import InvalidPackage
from ...api.package import Package
from ...api.records import Record, Ref
from ..conan.graph import ResolvedConanGraph
from ..conan.types import InputScope, NativePackage, resolved_options
from .history import History
from .recipe import StoredRecipe
from .store import PackageStore

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ...api.runtime import Context
    from ..publication.hooks import ConanHooks, SelectedPin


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
            node=node,
        )
    return recipes


@dataclass(frozen=True)
class _View:
    root: Ref
    working: bool
    dev: bool
    recipes: Mapping[str, StoredRecipe]
    direct: Mapping[str, type[Package]]
    readers: Mapping[str, type[Package]] = field(default_factory=frozendict)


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
        self._initialize(
            catalog,
            ref,
            ResolvedConanGraph(graph),
            lockfile=lockfile,
            mode="published" if recipe_file is None else ("dev" if dev else "working"),
        )

        if log.isEnabledFor(logging.INFO):
            dependencies = [
                recipe for recipe in self._view.recipes.values() if recipe.record.ref != ref
            ]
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
        mode: Literal["working", "dev", "published"],
    ) -> None:
        working = mode != "published"
        if working:
            native.validate_root(ref)
        recipes = frozendict(_graph_recipes(native))
        inputs = getattr(native.native.root.conanfile, "_inputs", {}) if working else {}
        direct = frozendict({name: item.result for name, item in inputs.items()})
        self._view = _View(ref, working, mode == "dev", recipes, direct)
        self._store = PackageStore(catalog._client, native, recipes, lockfile)

    def _new_view(self, view: _View) -> Graph:
        """Share only the resolved storage. Never rerun Conan to construct a view."""
        graph = Graph.__new__(Graph)
        graph._store = self._store
        graph._view = view
        return graph

    @property
    def _resolved(self) -> ResolvedConanGraph:
        return self._store.resolved

    @property
    def root_ref(self) -> Ref:
        return self._view.root

    @property
    def dev(self) -> bool:
        return self._view.dev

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
        readers_by_id = frozendict({**self._view.readers, **defaults})
        return self._new_view(replace(self._view, readers=readers_by_id))

    def for_package(self, package: Package | Ref) -> Graph:
        """Scope the graph to one package, preserving its reader and the shared files."""
        if isinstance(package, Package):
            root = self.resolve_ref(package.ref)
            if not self._matches_selection(package):
                raise InvalidPackage(f"{root} has a different package ID in this graph")
            reader = type(package)
            reader._check_input(self.info(root))
        else:
            root = self.resolve_ref(package)
            reader = self.reader(root)
        # A restriction of the existing topological order keeps independent inputs stable.
        recipes = self._view.recipes
        if root != self.root_ref:
            visible = {item.ref._logical for item in self.walk((root,))}
            recipes = frozendict({k: v for k, v in recipes.items() if k in visible})
        return self._new_view(
            _View(
                root,
                False,
                False,
                recipes,
                frozendict({root.package_name: reader}),
                self._view.readers,
            )
        )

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
        if self._view.working and ref == self.root_ref:
            return getattr(self.loaded_recipe(ref), "result", Package)
        schema_id = self.info(ref).schema_id
        if reader := self._view.direct.get(ref.package_name):
            return reader
        return self._view.readers.get(schema_id, Package) if schema_id else Package

    def loaded_recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        if self._view.working and ref == self.root_ref:
            return self._resolved.native.root.conanfile
        return self._resolved.package(self.resolve_ref(ref))

    def package_id(self, ref: Ref) -> str:
        return self.loaded_recipe(ref).pref.package_id

    def _inherited_pins(self) -> tuple[SelectedPin, ...]:
        if not self._view.working:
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

    def _history(self, ref: Ref) -> History:
        return self._recipe(ref).history

    def _built_from(self, result: Package | Ref, source: Package | Ref, *, direct: bool) -> bool:
        result_ref = result.ref if isinstance(result, Package) else result
        if isinstance(result, Package) and not self._matches_selection(result):
            return False
        ref = source.ref if isinstance(source, Package) else source
        package_id = source.package_id if isinstance(source, Package) else None
        if ref._logical in self._view.recipes:
            if not self._matches_selection(source):
                return False
            ref = self.resolve_ref(ref)
            package_id = self.package_id(ref)
        elif not ref.revision:
            raise InvalidPackage(f"Specify an exact revision for {ref} outside the resolved graph")
        elif isinstance(source, Package) and package_id is None:
            raise InvalidPackage(
                f"No package ID selected for {ref}. Pass an exact Ref to check only the revision."
            )
        return self._history(result_ref).contains(ref, package_id, direct=direct)

    def _matches_selection(self, value: Package | Ref) -> bool:
        ref = value.ref if isinstance(value, Package) else value
        selected = self.info(ref.without_revision())
        if ref.revision and selected.ref != ref:
            return False
        return not isinstance(value, Package) or value.package_id in (None, selected.package_id)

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
        root = self._view.working and target == self.root_ref
        if scope == "dev" and not (root and self.dev):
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
        return tuple(recipe.record.ref for recipe in self._view.recipes.values())

    def artifact(self, ref: Ref | None = None) -> Record:
        return self._store.artifact(self.resolve_ref(ref or self.root_ref))

    def get(
        self, refs: tuple[Ref, ...] | None = None, *, with_sources: bool = False
    ) -> tuple[Record, ...]:
        """Install each requested package once, batching any required source checkouts."""
        selected = (
            self.topological_refs
            if refs is None
            else tuple(dict.fromkeys(map(self.resolve_ref, refs)))
        )
        self._store.fetch(selected, set(selected) if with_sources else set())
        return tuple(self.artifact(ref) for ref in selected)

    def resolve_ref(self, ref: Ref) -> Ref:
        """Match a requested reference against this graph's fixed revision selection."""
        return self._recipe(ref).record.ref

    def _recipe(self, ref: Ref) -> StoredRecipe:
        recipe = self._view.recipes.get(ref._logical)
        if recipe is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and recipe.record.ref != ref:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return recipe
