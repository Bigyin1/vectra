"""Public catalog API over Conan package operations."""

from __future__ import annotations

from pathlib import Path

from .._internal.client import ConanClient
from .._internal.package import StoredPackage
from .._internal.references import REVISION
from .errors import Conflict, InvalidPackage, NotFound
from .recipes import PackageRecipe
from .records import Record, Ref


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read recipe metadata without installing package contents."""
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
        package_id, _, revision = suffix.partition("#")
        recipe_ref = Ref(recipe)
        if (
            recipe_ref.revision is None
            or not REVISION.fullmatch(package_id)
            or not REVISION.fullmatch(revision)
            or revision == "latest"
        ):
            raise InvalidPackage("Expected name/version#RREV:package_id#PREV")
        stored = self._package(recipe_ref).recipe()
        return stored.artifact(self._client.download_binary(ref), ref)

    def get_with_sources(self, ref: Ref) -> Record:
        """Get package files and the Git checkout when the recipe declares one."""
        return self._package(ref).get(with_sources=True)

    def get_result(self, primary_ref: Ref, result_ref: Ref) -> Record:
        """Fetch the specified published result of an exact component release."""
        if (
            not isinstance(primary_ref, Ref)
            or primary_ref.revision is None
            or self.info(primary_ref).primary_ref != primary_ref
        ):
            raise InvalidPackage(f"{primary_ref} is not an exact primary package reference")
        result = self._package(result_ref).recipe()
        if result.record.primary_ref != primary_ref:
            raise InvalidPackage(f"{result_ref} does not belong to {primary_ref}")
        binaries = self._client.list_packages(f"{result.reference}:*#*").get(result.reference, ())
        if not binaries:
            raise NotFound(f"No published binary for {result_ref}")
        if len(binaries) != 1:
            raise Conflict(f"Multiple published binaries for {result_ref}")
        (binary,) = binaries
        if not result.record._packaged_names:
            return result.record._with_contents(binary_ref=binary)
        return result.artifact(self._client.download_binary(binary), binary)

    def read_recipe(self, path: str | Path = "conanfile.py") -> PackageRecipe:
        """Load a checked-in Vectra recipe through Conan's local inspector."""
        file = Path(path).expanduser().resolve()
        if file.name != "conanfile.py":
            raise InvalidPackage("A Vectra recipe must be named conanfile.py")
        recipe = self._client.inspect_recipe(file)
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage(f"{file} must inherit from PackageRecipe")
        return recipe

    def _package(self, ref: Ref) -> StoredPackage:
        return StoredPackage(self, ref)


__all__ = ["Catalog"]
