"""Inspect working recipes and select published recipes without installing packages."""

from __future__ import annotations

from pathlib import Path

from ...api import PackageRecipe
from ..conan import registry
from ..conan.client import ConanClient
from ..errors import Conflict, InvalidPackage, NotFound
from .recipe import StoredRecipe
from .records import Ref


def read_recipe(client: ConanClient, path: str | Path) -> PackageRecipe:
    """Load a checked-in Vectra recipe through Conan's local inspector."""
    file = Path(path).expanduser().resolve()
    if file.name != "conanfile.py":
        raise InvalidPackage("A Vectra recipe must be named conanfile.py")
    recipe = client.inspect_recipe(file)
    if not isinstance(recipe, PackageRecipe):
        raise InvalidPackage(f"{file} must inherit from PackageRecipe")
    try:
        _ = recipe._package_types
    except InvalidPackage as error:
        raise InvalidPackage(f"{file}: {error}") from error
    return recipe


def published_recipe(client: ConanClient, ref: Ref) -> StoredRecipe:
    """Honor an exact revision, or select the latest when the package permits it."""
    reference = str(ref)
    multiple = False
    if ref.revision is None:
        revisions = registry.list_packages(client, f"{ref}#*")
        multiple = len(revisions) > 1
        if multiple:
            revisions = registry.list_packages(client, f"{ref}#latest")
        if not revisions:
            raise NotFound(ref)
        reference = next(iter(revisions))
    recipe = StoredRecipe(client.download_recipe(reference), reference=reference)
    if multiple and not recipe.record._allows_recipe_revisions:
        raise Conflict(f"Multiple published recipe revisions for {ref}")
    return recipe
