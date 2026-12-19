"""Public catalog API over Conan package operations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, overload

from .._internal.conan.client import ConanClient
from .._internal.conan.registry import require_binary
from .._internal.packages.graph import Graph as Graph
from .._internal.packages.lookup import StoredPackage
from .._internal.stages.lock import stage_ref
from .errors import InvalidPackage
from .recipes import PackageRecipe, StageRecipe
from .records import Record, Ref

if TYPE_CHECKING:
    from .runtime import StageContext
    from .runtime.context import RecipeContext

ContextT = TypeVar("ContextT", bound="RecipeContext")


class Catalog:
    """Publish and search packages using an already configured Conan client."""

    def __init__(
        self, home: str | Path | None = None, *, remote: str | None = None, timeout: float = 60
    ) -> None:
        self._client = ConanClient(Path(home) if home is not None else None, remote, timeout)

    def info(self, ref: Ref) -> Record:
        """Read recipe metadata, selecting the latest primary revision for a version-only ref."""
        return self._package(ref).recipe().record

    def get(self, ref: Ref | str, *, with_sources: bool = False) -> Record:
        """Get files by recipe reference or by a full Conan binary reference."""
        if isinstance(ref, Ref):
            return self._package(ref).get(with_sources=with_sources)
        if not isinstance(ref, str):
            raise InvalidPackage("Expected a recipe reference or a full Conan binary reference")
        if ":" not in ref:
            return self._package(Ref(ref)).get(with_sources=with_sources)
        return self._get_binary(ref, with_sources=with_sources)

    def _get_binary(
        self, ref: str, *, with_sources: bool, check: Callable[[Record], None] | None = None
    ) -> Record:
        package = self._package(stage_ref(ref))
        stored = package.recipe()
        if check is not None:
            check(stored.record)
        if with_sources and stored.has_source:
            return package.install(stored, with_sources=True, binary=ref)
        if not stored.record._metadata.files:
            require_binary(self._client, ref)
        return stored.fetch_binary(self._client, ref)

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

    @overload
    def context(
        self,
        recipe: PackageRecipe | Ref,
        *,
        expected: type[ContextT],
        **options: object,
    ) -> ContextT: ...

    @overload
    def context(
        self, recipe: StageRecipe, *, expected: None = None, **options: object
    ) -> StageContext: ...

    @overload
    def context(
        self,
        recipe: PackageRecipe | Ref,
        *,
        expected: None = None,
        **options: object,
    ) -> RecipeContext: ...

    def context(
        self,
        recipe: PackageRecipe | Ref,
        *,
        expected: type[RecipeContext] | None = None,
        **options: object,
    ) -> RecipeContext:
        """Open one tool invocation, optionally checking the flow's context type."""
        from .runtime.context import RecipeContext

        if isinstance(recipe, StageRecipe):
            stage: type[StageContext] = recipe.stage.context
            _check_context(stage, expected)
            return stage._from_recipe(self, recipe, **options)
        if isinstance(recipe, Ref):
            if options:
                raise InvalidPackage("Context options require a working stage recipe")
            _check_context(RecipeContext, expected)
            return RecipeContext(self, recipe)
        raise InvalidPackage("Expected a component or stage recipe or a primary reference")

    def resolve(self, project: PackageRecipe | Ref, *, lockfile: Path | None = None) -> Graph:
        """Resolve a local recipe or a reference once for a set of tool queries."""

        if isinstance(project, Ref):
            return Graph(self, project, lockfile=lockfile)
        if lockfile is not None:
            raise InvalidPackage("A working recipe uses its own lockfile")
        return project._resolve(self)

    def _package(self, ref: Ref) -> StoredPackage:
        return StoredPackage(self, ref)


def _check_context(cls: type[RecipeContext], expected: type[RecipeContext] | None) -> None:
    if expected is not None and not issubclass(cls, expected):
        raise InvalidPackage(f"Expected {expected.__name__}, got {cls.__name__}")


__all__ = ["Catalog", "Graph"]
