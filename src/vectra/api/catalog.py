"""Public catalog API over Conan package operations."""

from __future__ import annotations

from pathlib import Path

from .._internal.client import ConanClient
from .._internal.package import LocalPackage, StoredPackage
from .._internal.references import REVISION, from_conan_reference
from .errors import Conflict, InvalidPackage, NotFound
from .query import SearchQuery
from .recipes import PackageRecipe
from .records import LocalRecord, Record, Ref


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    @property
    def cache_directory(self) -> Path:
        """The package storage directory selected by the configured client."""
        return self._client.cache_directory

    def search(self, query: SearchQuery, *, all_revisions: bool = False) -> tuple[Record, ...]:
        """Find latest matching revisions, or history when all_revisions is requested."""
        return tuple(self.info(ref) for ref in self.search_refs(query, all_revisions=all_revisions))

    def search_refs(self, query: SearchQuery, *, all_revisions: bool = False) -> tuple[Ref, ...]:
        """Find exact coordinates without downloading recipes or reading payloads."""
        pattern = query._conan_pattern(all_revisions=all_revisions)
        refs = []
        for reference, revisions in self._client.index(pattern).items():
            for revision in revisions.revisions:
                try:
                    ref = from_conan_reference(f"{reference}#{revision}")
                except InvalidPackage:
                    # A search can include Conan names outside the Vectra grammar.
                    continue
                if query._matches_ref(ref):
                    refs.append(ref)
        return tuple(sorted(refs))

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

    def get_result(self, primary_ref: Ref, result_type: str) -> Record:
        """Fetch the unique result of this exact primary release and result type."""
        if not isinstance(primary_ref, Ref) or primary_ref.revision is None:
            raise InvalidPackage("Result lookup requires an exact primary package reference")
        primary = self.info(primary_ref)
        if primary.primary_ref != primary_ref:
            raise InvalidPackage(f"{primary_ref} is not a primary package")

        matches = self._result_refs(primary_ref, result_type)
        if not matches:
            raise NotFound(f"No {result_type!r} result for {primary_ref}")
        if len(matches) > 1:
            raise Conflict(f"Multiple {result_type!r} results for {primary_ref}")
        return self._package(matches[0]).resolved_graph(None).artifact(allow_editable=False)

    def read_recipe(self, path: str | Path = "conanfile.py") -> PackageRecipe:
        """Load a checked-in Vectra recipe through Conan's local inspector."""
        file = Path(path).expanduser().resolve()
        if file.name != "conanfile.py":
            raise InvalidPackage("A Vectra recipe must be named conanfile.py")
        recipe = self._client.inspect_recipe(file)
        if not isinstance(recipe, PackageRecipe):
            raise InvalidPackage(f"{file} must inherit from PackageRecipe")
        return recipe

    def publish(
        self,
        recipe_file: Path,
        record: LocalRecord,
        *,
        dependencies: tuple[Ref, ...] = (),
        lockfile: Path | None = None,
    ) -> Record:
        """Publish an existing recipe with the metadata and files from a local record.

        A downstream result must be the unique revision for its primary release
        and result type. Serialize publishers for the same release in CI.
        """
        self._client.require_remote()
        return self._local_package(
            record, dependencies, lockfile, recipe_file=recipe_file
        ).publish()

    def _check_result_publication(self, ref: Ref, primary: Ref | None) -> None:
        if primary is None or ref.type is None:
            return
        for existing in self._result_refs(primary, ref.type):
            if existing != ref:
                raise Conflict(
                    f"Result {ref.type!r} for {primary} is already published as {existing}"
                )

    def _result_refs(self, primary: Ref, result_type: str) -> list[Ref]:
        query = SearchQuery.for_component(primary, type=result_type, version=primary.version)
        matches = [primary] if primary.type == result_type else []
        matches.extend(
            candidate
            for candidate in self.search_refs(query, all_revisions=True)
            if candidate != primary and self.info(candidate).primary_ref == primary
        )
        return matches

    def _package(self, ref: Ref) -> StoredPackage:
        return StoredPackage(self, ref)

    def _local_package(
        self,
        record: LocalRecord,
        dependencies: tuple[Ref, ...],
        lockfile: Path | None,
        *,
        recipe_file: Path | None = None,
    ) -> LocalPackage:
        return LocalPackage(
            self, record, dependencies=dependencies, lockfile=lockfile, recipe_file=recipe_file
        )


__all__ = ["Catalog"]
