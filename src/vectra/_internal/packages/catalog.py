"""Conan operations for Vectra commands and integration tests."""

from __future__ import annotations

from pathlib import Path

from ...api import PackageRecipe
from ..conan.client import ConanClient
from ..conan.graph import validate_root
from ..conan.lockfile import validate_release_lockfile
from ..conan.types import NativeGraph
from ..errors import InvalidPackage
from ..publication.release import publish as publish_recipe
from .graph import Graph
from .lookup import StoredPackage
from .records import Record, Ref
from .references import binary_recipe


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read recipe metadata, selecting the latest RTL revision for a version-only ref."""
        return self._package(ref).recipe().record

    def get(self, ref: Ref | str) -> Record:
        """Get files by recipe reference or by a full Conan binary reference."""
        if isinstance(ref, Ref):
            return self._package(ref).get()
        if not isinstance(ref, str):
            raise InvalidPackage("Expected a recipe reference or a full Conan binary reference")
        recipe, _, suffix = ref.partition(":")
        if not suffix:
            return self._package(Ref(ref)).get()
        stored = self._package(binary_recipe(recipe, suffix)).recipe()
        return stored.artifact(self._client.download_binary(ref), ref)

    def get_with_sources(self, ref: Ref) -> Record:
        """Get package files and the Git checkout when the recipe declares one."""
        return self._package(ref).get(with_sources=True)

    def read_recipe(self, path: str | Path = "conanfile.py") -> PackageRecipe:
        """Load a checked-in Vectra recipe through Conan's local inspector."""
        file = Path(path).expanduser().resolve()
        if file.name != "conanfile.py":
            raise InvalidPackage("A Vectra recipe must be named conanfile.py")
        recipe = self._client.inspect_recipe(file)
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage(f"{file} must inherit from PackageRecipe")
        try:
            _ = recipe._package_types
        except InvalidPackage as error:
            raise InvalidPackage(f"{file}: {error}") from error
        return recipe

    def resolve(self, recipe: PackageRecipe, *, dev: bool = False) -> NativeGraph:
        """Resolve the working recipe for inspection without installing its inputs."""
        graph = self._client.graph(
            Path(recipe.recipe_folder) / "conanfile.py", lockfile=recipe.lockfile, dev=dev
        )
        validate_root(graph, recipe._package_ref)
        return graph

    def installed_graph(
        self, project: PackageRecipe | Ref, *, dev: bool = False, lockfile: Path | None = None
    ) -> Graph:
        """Install a working recipe with its own lock or a published package by reference."""
        if isinstance(project, Ref):
            native = self._client.install(
                requires=(str(project),),
                lockfile=lockfile,
                update=project.revision is None
                and lockfile is None
                and self._client.remote is not None,
            )
            return Graph(self._client, native)
        native = self._client.install(
            Path(project.recipe_folder) / "conanfile.py", lockfile=project.lockfile, dev=dev
        )
        return Graph(self._client, native, local=project._package_ref)

    def publish(self, recipe: PackageRecipe) -> Record:
        """Publish the recipe's declared outputs with its resolved inputs."""
        record = recipe._publication_input()
        validate_release_lockfile(recipe.lockfile)
        path = Path(recipe.recipe_folder) / "conanfile.py"
        graph = self.resolve(recipe)
        for node in graph.nodes:
            if node.recipe == "Editable":
                raise InvalidPackage(f"Publication cannot use editable input {node.ref}")
        requirements = tuple(
            Ref(dep.ref.repr_notime())
            for dep in graph.root.conanfile.dependencies.direct_host.values()
        )
        return publish_recipe(
            self,
            path,
            record,
            dependencies=requirements,
            lockfile=recipe.lockfile,
        )

    def _package(self, ref: Ref) -> StoredPackage:
        return StoredPackage(self, ref)


__all__ = ["Catalog"]
