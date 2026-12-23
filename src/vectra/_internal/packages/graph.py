"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Literal

from frozendict import frozendict

from ...api.errors import InvalidPackage
from ...api.package import Package
from ...api.records import Record, Ref
from ..conan.graph import ResolvedConanGraph
from ..conan.types import (
    InputScope,
    NativePackage,
    missing_binary,
    project_recipe,
    resolved_options,
)
from ..publication.binary import requirement_refs
from .recipe import StoredRecipe
from .store import PackageStore

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ...api.recipes import Input, PackageRecipe
    from ...api.runtime import Context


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
    project: PackageRecipe | None = None
    build_only: bool = False


@dataclass(frozen=True)
class _Selection:
    """A reference alone asks for a revision. A reader also selects a configuration."""

    ref: Ref
    reader: type[Package] | None = None
    package_id: str | None = None

    @classmethod
    def of(cls, value: Package | Ref) -> _Selection:
        if isinstance(value, Package):
            return cls(value.ref, type(value), value.package_id)
        return cls(value)

    def matches(self, selected: Record) -> bool:
        if self.ref.revision and selected.ref != self.ref:
            return False
        return self.package_id is None or self.package_id == selected.package_id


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
            graph = client.graph((str(ref),), lockfile=lockfile, update=update)
            (root,) = graph.root.conanfile.dependencies.direct_host.values()
            ref = Ref(root.ref.repr_notime())
        else:
            graph = client.graph(recipe_file, lockfile=lockfile, dev=dev)
        self._initialize(
            catalog,
            ref,
            ResolvedConanGraph(graph),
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
        mode: Literal["working", "dev", "published"],
    ) -> None:
        working = mode != "published"
        if working:
            native.validate_root(ref)
        recipes = frozendict(_graph_recipes(native))
        project = project_recipe(native.native.root.conanfile) if working else None
        inputs = project._inputs if project else {}
        direct = frozendict({name: item.result for name, item in inputs.items()})
        self._view = _View(ref, working, mode == "dev", recipes, direct, project)
        self._store = PackageStore(catalog._client, native, recipes)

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

    def _history_record(self, ref: Ref) -> Record:
        """A previous history query may have returned a skipped package."""
        if ref._logical in self._view.recipes:
            return self.info(ref)
        return self._store.build_recipe(ref).record

    def for_package(self, package: Package | Ref) -> Graph:
        """Scope the graph to one package, preserving its reader and the shared files."""
        selection = _Selection.of(package)
        selected = self.info(selection.ref)
        root = selected.ref
        if not selection.matches(selected):
            raise InvalidPackage(f"{root} has a different package ID in this graph")
        reader = selection.reader or self.reader(root)
        if selection.reader:
            reader._check_input(selected)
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
                frozendict({**self._view.direct, root.package_name: reader}),
            )
        )

    @property
    def _build_only(self) -> bool:
        return self._view.build_only

    def _build_view(self, package: Package | Ref) -> Graph:
        """Select published build edges without exposing them as runtime inputs."""
        selection = _Selection.of(package)
        if self._view.working and selection.ref == self.root_ref:
            raise InvalidPackage("Use build_inputs for the working recipe")
        selected = self._history_record(selection.ref)
        if not selection.matches(selected):
            raise InvalidPackage(f"{selected.ref} has a different package ID in this graph")
        if selected.is_editable:
            raise InvalidPackage(f"Editable package {selected.ref} has no published build inputs")
        return self._new_view(
            _View(selected.ref, False, False, self._view.recipes, {}, build_only=True)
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
        if self._view.project and ref == self.root_ref:
            return self._view.project._layout.reader
        return self._view.direct.get(ref.package_name, Package)

    def loaded_recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        if self._view.working and ref == self.root_ref:
            return self._resolved.native.root.conanfile
        return self._resolved.package(self.resolve_ref(ref))

    def package_id(self, ref: Ref) -> str:
        return self.loaded_recipe(ref).pref.package_id

    @property
    def _declarations(self) -> Mapping[str, Input]:
        return self._view.project._inputs if self._view.project else {}

    def _declares(self, name: str, required: frozenset[str]) -> bool:
        """Only direct edges of the working root carry local input declarations."""
        item = self._declarations.get(name)
        return item is not None and required.issubset(item.result._ids())

    def _input_group(self, name: str) -> str | None:
        """Input purposes are local to the recipe that declared the edge."""
        item = self._declarations.get(name)
        return item.group if item else None

    def _check_publication_binaries(self) -> None:
        """Reject unavailable archives without downloading the resolved packages."""
        for ref, node in self._resolved.nodes.items():
            if missing_binary(node) and self._recipe(ref).needs_archive:
                raise InvalidPackage(
                    f"Cannot publish {self.root_ref}. Missing Conan binary for "
                    f"{ref}:{node.pref.package_id} with options {self.options(ref)}. "
                    "Publish this configuration or change the selected profile and options."
                )

    def _built_from(self, result: Package | Ref, source: Package | Ref, *, direct: bool) -> bool:
        target = _Selection.of(result)
        selected = self._history_record(target.ref)
        if not target.matches(selected):
            return False
        origin = _Selection.of(source)
        ref, package_id = origin.ref, origin.package_id
        if ref._logical in self._view.recipes:
            if not origin.matches(self.info(ref.without_revision())):
                return False
            ref = self.resolve_ref(ref)
            package_id = self.package_id(ref)
        elif not ref.revision:
            raise InvalidPackage(f"Specify an exact revision for {ref} outside the resolved graph")
        elif origin.reader and package_id is None:
            raise InvalidPackage(
                f"No package ID selected for {ref}. Pass an exact Ref to check only the revision."
            )
        return any(
            package.ref.repr_notime() == str(ref)
            and (package_id is None or package.pref.package_id == package_id)
            for package in self._build_ancestors(selected.ref, direct=direct)
        )

    @staticmethod
    def _direct_build(parent: NativePackage) -> Iterable[NativePackage]:
        data = parent.conan_data or {}
        if "vectra" not in data:
            return
        selected = {dep.ref.repr_notime(): dep for dep in parent.dependencies.direct_host.values()}
        for key in requirement_refs(data, "build"):
            if key not in selected:
                raise InvalidPackage(
                    f"Cannot verify build input {key} of {parent.ref.repr_notime()}"
                )
            yield selected[key]

    def _build_ancestors(self, ref: Ref, *, direct: bool) -> Iterable[NativePackage]:
        """Follow only published build edges, including Conan's skipped binaries."""
        pending = [self._resolved.hosts[str(ref)].conanfile]
        seen: set[str] = set()
        while pending:
            parent = pending.pop()
            for dep in self._direct_build(parent):
                key = dep.ref.repr_notime()
                if key in seen:
                    continue
                seen.add(key)
                yield dep
                if not direct:
                    pending.append(dep)

    def _selected_ref(self, package: Package) -> Ref:
        selection = _Selection.of(package)
        selected = self.info(selection.ref.without_revision())
        if not selection.matches(selected):
            raise InvalidPackage(f"{package.ref} differs from the selected package")
        return selected.ref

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
        if self._build_only:
            parent = self._resolved.hosts[str(target)].conanfile
            return tuple(
                self.info(Ref(dep.ref.repr_notime())) for dep in self._direct_build(parent)
            )
        return self._visible_inputs(target, scope)

    def _visible_inputs(self, target: Ref, scope: InputScope | None) -> tuple[Record, ...]:
        package = self.loaded_recipe(target)
        root = self._view.working and target == self.root_ref
        if scope == "dev" and not (root and self.dev):
            return ()
        selected = {
            item.ref.name: Ref(item.ref.repr_notime())
            for item in package.dependencies.direct_host.values()
        }
        inputs = self._declarations if root else self._recipe(target).inputs
        if not root and not self._recipe(target).native:
            for build_ref in requirement_refs(self._recipe(target).data, "build"):
                selected.pop(Ref(build_ref).package_name, None)
        if not root and inputs:
            # Editable packages only expose their runtime inputs.
            selected = {
                name: selected[name]
                for name, item in inputs.items()
                if item._active(root=False, dev=False) and name in selected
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
        if self._build_only:
            return tuple(reversed(self._store.host_order))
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
        if recipe is None and self._build_only:
            return self._store.build_recipe(ref)
        if recipe is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and recipe.record.ref != ref:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return recipe
