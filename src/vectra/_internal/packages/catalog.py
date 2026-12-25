"""Conan operations for Vectra commands and integration tests."""

from __future__ import annotations

from pathlib import Path

from ...api import PackageRecipe
from ..conan import workspace
from ..conan.client import ConanClient
from ..conan.graph import host_nodes, validate_graph, validate_root
from ..conan.lockfile import create_lockfile, validate_release_lockfile
from ..conan.types import NativeGraph, NativeNode
from ..errors import Conflict, InvalidPackage
from ..publication.release import publish as publish_recipe
from . import lookup
from .graph import Graph
from .recipe import StoredRecipe, read_node
from .records import Record, Ref
from .references import binary_recipe
from .workspace import Workspace


def _direct_node(graph: NativeGraph) -> NativeNode:
    validate_graph(graph)
    ((_, node),) = host_nodes(graph, direct=True)
    return node


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def workspace(self, path: str | Path = "conanws.yml") -> Workspace:
        return Workspace(self._client, path)

    def lock(self, path: Path, *, update: bool = False) -> Path:
        return create_lockfile(self._client, path.resolve(), update=update)

    def read_recipe(self, path: str | Path = "conanfile.py") -> PackageRecipe:
        return lookup.read_recipe(self._client, path)

    def published_recipe(self, ref: Ref) -> StoredRecipe:
        return lookup.published_recipe(self._client, ref)

    def get_binary(self, ref: str) -> Record:
        """Fetch an exact Conan binary without installing dependencies."""
        stored = self.published_recipe(binary_recipe(ref))
        return stored.artifact(self._client.download_binary(ref), ref)

    def get(self, ref: Ref, *, with_sources: bool = False) -> Record:
        """Get package files and optionally the declared Git checkout."""
        if workspace.is_editable(self._client, ref._logical):
            graph = self._client.graph(requires=(str(ref),))
            return read_node(_direct_node(graph), self._client)
        recipe = self.published_recipe(ref)
        fetch_source = with_sources and recipe.has_source
        if not recipe.record.artifacts.packaged and not fetch_source:
            return recipe.record.with_contents()
        graph = self._client.install(requires=(recipe.reference,), sources=fetch_source)
        node = _direct_node(graph)
        if node.recipe == "Editable":
            raise Conflict("Workspace changed; resolve the project again")
        if node.conanfile.ref.repr_notime() != recipe.reference:
            raise InvalidPackage(f"Conan selected a different revision for {recipe.reference}")
        return recipe.installed(
            node.conanfile, source_client=self._client if fetch_source else None
        )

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
            self._client,
            path,
            record,
            dependencies=requirements,
            lockfile=recipe.lockfile,
        )


__all__ = ["Catalog"]
