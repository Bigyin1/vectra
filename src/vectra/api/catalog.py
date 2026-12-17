"""Public catalog API over Conan package operations."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from .._internal.conan.client import ConanClient
from .._internal.conan.registry import require_binary
from .._internal.packages.lookup import StoredPackage
from .._internal.packages.references import binary_recipe
from .._internal.packages.selection import StageResolver
from .errors import InvalidPackage
from .recipes import PackageRecipe
from .records import Record, Ref
from .stages import LockedStages, MultiStageComponent, StagePins


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read recipe metadata, selecting the latest primary revision for a version-only ref."""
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
        if not stored.record._packaged_names:
            require_binary(self._client, ref)
            return stored.record._with_contents(binary_ref=ref)
        return stored.artifact(self._client.download_binary(ref), ref)

    def _stage_resolver(self, request: MultiStageComponent) -> StageResolver:
        """Scope registry lookups and their cache to one implementation request."""
        return StageResolver(self, request)

    def _stage_candidates(
        self, request: MultiStageComponent, stage: str
    ) -> Iterator[tuple[Ref, StagePins | None, str]]:
        """Inspect all histories for this primary, including alternatives to the pinned branch."""
        query = replace(request, final_stage=stage, constraints={})
        return self._stage_resolver(query).candidates()

    def resolve_stages(
        self, request: MultiStageComponent, *, lock: StagePins | LockedStages | None = None
    ) -> StagePins:
        """Choose the newest compatible history, or validate an exact selection."""
        return self._stage_resolver(request).resolve(lock)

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
        if result_ref == primary_ref.without_revision():
            result_ref = primary_ref
        return self._package(result_ref).result(primary_ref)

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
