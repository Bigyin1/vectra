"""Conan operations for Vectra commands and integration tests."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ...api import PackageRecipe
from ..conan.client import ConanClient
from ..conan.graph import validate_root
from ..conan.lockfile import validate_release_lockfile
from ..conan.types import NativeGraph
from ..errors import InvalidPackage
from ..publication.release import publish as publish_recipe
from .lookup import StoredPackage
from .records import JSON, Record, Ref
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
        return recipe

    def resolve(self, recipe: PackageRecipe, *, install: bool = False) -> NativeGraph:
        resolve = self._client.install if install else self._client.graph
        graph = resolve(Path(recipe.recipe_folder) / "conanfile.py", lockfile=recipe.lockfile)
        validate_root(graph, recipe._package_ref)
        return graph

    def publish(
        self,
        recipe: PackageRecipe,
        *,
        files: Mapping[str, Path] | None = None,
        payload: JSON = None,
        external_names: frozenset[str] = frozenset(),
    ) -> Record:
        """Publish the declared files or the supplied outputs with their resolved inputs.

        Names in ``external_names`` point to files on shared storage.
        Packaged RTL retains its declared source manifest with supplied outputs.
        """
        record = recipe._publication_input(payload)
        if recipe.output_schema:
            if files is not None or external_names:
                raise InvalidPackage("Choose output_schema or explicit publication files")
            recipe._collect_outputs(record)
        else:
            recipe._set_publication_files(record, files, external_names)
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
