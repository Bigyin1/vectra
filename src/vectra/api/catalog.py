"""Public catalog API over Conan package operations."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar, overload

from .._internal.conan import registry, workspace
from .._internal.conan.client import ConanClient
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
        readers: tuple[type[Package], ...] = (),
    ) -> None:
        self._readers: dict[str, type[Package]] = {}
        for reader in readers:
            schema_id, _ = reader._schema()
            if schema_id in self._readers:
                raise InvalidPackage(f"Multiple default readers for {schema_id!r}")
            self._readers[schema_id] = reader
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read recipe metadata, selecting the latest revision for a version-only ref."""
        return self._stored_recipe(ref).record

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
        if workspace.editable(self._client, str(ref)) is not None:
            return self.resolve(ref).get((ref,), with_sources=with_sources)[0]
        return self._stored_recipe(ref).install(self._client, with_sources=with_sources)

    def _get_binary(self, ref: str, *, with_sources: bool) -> Record:
        recipe, _, suffix = ref.partition(":")
        stored = self._stored_recipe(binary_recipe(recipe, suffix))
        if with_sources and stored.has_source:
            return stored.install(self._client, with_sources=True, binary=ref)
        if not stored.bundled_files:
            registry.require_binary(self._client, ref)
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
        **options: object,
    ) -> Execution[ContextT]: ...

    @overload
    def prepare(
        self,
        recipe: PackageRecipe,
        *,
        expected: None = None,
        dev: bool = False,
        **options: object,
    ) -> Execution[Context]: ...

    def prepare(
        self,
        recipe: PackageRecipe,
        *,
        expected: type[Context] | None = None,
        dev: bool = False,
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
        return Execution(self, recipe, cls, dev=dev, **options)

    def context(self, ref: Ref) -> Context:
        """Inspect the inputs of a selected release without creating a working execution."""
        if not isinstance(ref, Ref):
            raise InvalidPackage("Expected a published Ref. Use prepare() for a working recipe")
        graph = self.resolve(ref)
        return Context(ref=graph.root_ref, _resolve=lambda: graph)

    def resolve(
        self, project: PackageRecipe | Package | Ref, *, lockfile: Path | None = None
    ) -> Graph:
        """Resolve a local recipe or a reference once for a set of tool queries."""

        if isinstance(project, Package):
            graph = Graph(self, project.ref, lockfile=lockfile)
            graph._direct_readers[project.ref.package_name] = type(project)
            return graph
        if isinstance(project, Ref):
            return Graph(self, project, lockfile=lockfile)
        if lockfile is not None:
            raise InvalidPackage("A working recipe uses its own lockfile")
        return project._resolve(self)


__all__ = ["Catalog", "Graph"]
