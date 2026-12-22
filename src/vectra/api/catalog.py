"""Public catalog API over Conan package operations."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TypeVar, overload

from .._internal.conan import registry, workspace
from .._internal.conan.client import ConanClient
from .._internal.conan.graph import ResolvedConanGraph
from .._internal.conan.metadata import documents
from .._internal.packages.graph import Graph as Graph
from .._internal.packages.recipe import StoredRecipe
from .._internal.packages.references import binary_recipe
from .errors import InvalidPackage, NotFound
from .package import Package
from .recipes import PackageRecipe
from .records import Record, Ref
from .runtime import Context, Execution

ContextT = TypeVar("ContextT", bound=Context)


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self,
        home: str | Path | None = None,
        *,
        remote: str | None = None,
        timeout: float = 60,
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read metadata for the binary selected by the current Conan configuration."""
        if not isinstance(ref, Ref):
            raise InvalidPackage("This operation requires a Ref with an exact version")
        return self._selected_recipe(ref).record

    def _selected_recipe(self, ref: Ref) -> StoredRecipe:
        if not ref.revision and not workspace.editable(self._client, str(ref)):
            latest = registry.list_recipes(self._client, f"{ref}#latest")
            if not latest:
                raise NotFound(ref)
            ref = Ref(latest[0])
        native = self._client.graph(requires=(str(ref),))
        (direct,) = native.root.conanfile.dependencies.direct_host.values()
        selected = Ref(direct.ref.repr_notime())
        return StoredRecipe.selected(self._client, ResolvedConanGraph(native).nodes[selected])

    def _stored_recipe(self, ref: Ref) -> StoredRecipe:
        if not isinstance(ref, Ref):
            raise InvalidPackage("This operation requires a Ref with an exact version")
        reference = str(ref)
        if ref.revision is None:
            latest = registry.list_recipes(self._client, f"{reference}#latest")
            if not latest:
                raise NotFound(ref)
            reference = latest[0]
        return StoredRecipe(self._client.download_recipe(reference), reference=reference)

    def get(self, ref: Ref | str, *, with_sources: bool = False) -> Record:
        """Get files by recipe reference or by a full Conan binary reference."""
        if isinstance(ref, str):
            if ":" in ref:
                return self._get_binary(ref, with_sources=with_sources)
            ref = Ref(ref)
        if not isinstance(ref, Ref):
            raise InvalidPackage("Expected a recipe reference or a full Conan binary reference")
        stored = self._selected_recipe(ref)
        if stored.is_editable:
            return self.resolve(ref).get((ref,), with_sources=with_sources)[0]
        return stored.install(self._client, with_sources=with_sources)

    def _get_binary(self, ref: str, *, with_sources: bool) -> Record:
        recipe, _, suffix = ref.partition(":")
        stored = self._stored_recipe(binary_recipe(recipe, suffix))
        if not stored.native:
            registry.require_binary(self._client, ref)
            stored = StoredRecipe(
                stored.directory,
                reference=recipe,
                documents=documents(self._client, ref),
                binary=ref,
            )
        if with_sources and stored.has_source:
            return stored.install(self._client, with_sources=True, binary=ref)
        return stored.fetch_binary(self._client, ref)

    def read_recipe(self, path: str | Path = "conanfile.py") -> PackageRecipe:
        """Load a checked-in Vectra recipe through Conan's local inspector."""
        file = Path(path).expanduser().resolve()
        if file.name != "conanfile.py":
            raise InvalidPackage("A Vectra recipe must be named conanfile.py")
        recipe = self._client.inspect_recipe(file)
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage(f"{file} must inherit from PackageRecipe")
        return recipe

    @overload
    def prepare(
        self,
        recipe: PackageRecipe,
        *,
        expected: type[ContextT],
        dev: bool = False,
        parameters: Mapping[str, object] | None = None,
        **options: object,
    ) -> Execution[ContextT]: ...

    @overload
    def prepare(
        self,
        recipe: PackageRecipe,
        *,
        expected: None = None,
        dev: bool = False,
        parameters: Mapping[str, object] | None = None,
        **options: object,
    ) -> Execution[Context]: ...

    def prepare(
        self,
        recipe: PackageRecipe,
        *,
        expected: type[Context] | None = None,
        dev: bool = False,
        parameters: Mapping[str, object] | None = None,
        **options: object,
    ) -> Execution[Context]:
        """Prepare a working recipe without running its transformation."""
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage("Expected a working recipe from read_recipe()")
        if not isinstance(dev, bool):
            raise InvalidPackage("dev must be a boolean")
        cls = recipe.context_type
        if expected is not None and not issubclass(cls, expected):
            raise InvalidPackage(f"Expected {expected.__name__}, got {cls.__name__}")
        if parameters is not None:
            options["parameters"] = parameters
        return Execution(self, recipe, cls, dev=dev, **options)

    def context(self, ref: Ref | Package, *, lockfile: Path | None = None) -> Context:
        """Inspect the inputs of a selected release without creating a working execution."""
        if not isinstance(ref, (Ref, Package)):
            raise InvalidPackage("Expected a published Ref. Use prepare() for a working recipe")
        graph = self.resolve(ref, lockfile=lockfile)
        return Context(ref=graph.root_ref, _resolve=lambda: graph)

    def resolve(
        self, project: PackageRecipe | Package | Ref, *, lockfile: Path | None = None
    ) -> Graph:
        """Resolve a local recipe or a reference once for a set of tool queries."""

        if isinstance(project, Package):
            graph = Graph(self, project.ref, lockfile=lockfile)
            return graph.for_package(project)
        if isinstance(project, Ref):
            return Graph(self, project, lockfile=lockfile)
        if lockfile is not None:
            raise InvalidPackage("A working recipe uses its own lockfile")
        return project._resolve(self)


__all__ = ["Catalog", "Graph"]
