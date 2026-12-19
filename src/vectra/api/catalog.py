"""Public catalog API over Conan package operations."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, overload

from .._internal.conan.client import ConanClient
from .._internal.conan.registry import require_binary
from .._internal.packages.graph import Graph as Graph
from .._internal.packages.lookup import StoredPackage
from .._internal.packages.references import binary_recipe
from .errors import InvalidPackage
from .recipes import ComponentRecipe, PackageRecipe, StageRecipe
from .records import Record, Ref

if TYPE_CHECKING:
    from .runtime import RecipeContext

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
        recipe, _, suffix = ref.partition(":")
        if not suffix:
            return self._package(Ref(ref)).get(with_sources=with_sources)
        package = self._package(binary_recipe(recipe, suffix))
        stored = package.recipe()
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
        from .runtime import RecipeContext, StageContext

        if options and not isinstance(recipe, ComponentRecipe):
            raise InvalidPackage("Context options require a working component recipe")
        if isinstance(recipe, StageRecipe):
            stage = _context_class(recipe, StageContext, expected)
            return stage._from_recipe(self, recipe)
        if isinstance(recipe, (ComponentRecipe, Ref)):
            primary = _context_class(recipe, RecipeContext, expected)
            if issubclass(primary, StageContext):
                raise InvalidPackage(f"Invalid primary context {primary.__name__}")
            return primary(self, recipe, **options)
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


def _context_class(
    recipe: ComponentRecipe | StageRecipe | Ref,
    base: type[ContextT],
    expected: type[RecipeContext] | None,
) -> type[ContextT]:
    """Fail before Conan resolution if the flow or tool requires a different context."""
    cls: type[RecipeContext] = base
    if isinstance(recipe, StageRecipe):
        cls = recipe.definition.context
    elif isinstance(recipe, ComponentRecipe) and hasattr(recipe, "primary_stage"):
        cls = recipe.primary_stage.context
    if not issubclass(cls, base):
        raise InvalidPackage(f"Expected {base.__name__}, got {cls.__name__}")
    if expected is not None and not issubclass(cls, expected):
        raise InvalidPackage(f"Expected {expected.__name__}, got {cls.__name__}")
    return cls


__all__ = ["Catalog", "Graph"]
