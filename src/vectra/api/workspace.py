"""Small wrappers around native workspace registration and repository opening."""

from __future__ import annotations

from pathlib import Path

from .._internal.conan import workspace
from .catalog import Catalog
from .errors import InvalidPackage
from .records import Ref


class Workspace:
    """Let Conan own workspace discovery, membership and editable selection."""

    def __init__(self, catalog: Catalog, path: str | Path = "conanws.yml") -> None:
        self._catalog = catalog
        self._path = Path(path).expanduser().resolve()
        if self._path.name != "conanws.yml":
            raise InvalidPackage("A workspace must be named conanws.yml")

    @property
    def path(self) -> Path:
        return self._path

    @property
    def members(self) -> dict[Ref, Path]:
        if not self.path.exists():
            return {}
        return {
            Ref(ref): path
            for ref, path in workspace.workspace_members(
                self._catalog._client, self.path.parent
            ).items()
        }

    def init(self) -> None:
        self._catalog._client.run("workspace", "init", str(self.path.parent))

    def add(self, directory: str | Path) -> None:
        """Register a directory that already contains a Conan recipe."""
        source = Path(directory).expanduser().resolve()
        if not (source / "conanfile.py").is_file():
            raise InvalidPackage(f"Workspace package requires a conanfile.py in {source}")
        if not self.path.exists():
            self.init()
        self._catalog._client.run("workspace", "add", str(source), workspace=self.path.parent)

    def open(self, ref: Ref, *, directory: str | Path | None = None) -> Path:
        """Open the published Git checkout and register the recipe within it."""
        recipe = self._catalog._package(ref).recipe()
        repository = recipe.repository
        checkout = (
            Path(directory).expanduser().resolve()
            if directory is not None
            else self.path.parent.parent / repository.checkout_name
        )
        if checkout.exists():
            workspace.check_checkout(
                self._catalog._client, checkout, repository, recipe.directory / "conanfile.py"
            )
        else:
            workspace.open_sources(self._catalog._client, recipe.reference, checkout)
        source = repository.recipe_directory(checkout)
        expected = ref.without_revision()
        if self._catalog.read_recipe(source / "conanfile.py")._package_ref != expected:
            raise InvalidPackage(f"Workspace recipe at {source} does not match {expected}")
        self.add(source)
        return source

    def remove(self, directory: str | Path) -> None:
        self._catalog._client.run(
            "workspace",
            "remove",
            str(Path(directory).expanduser().resolve()),
            workspace=self.path.parent,
        )


__all__ = ["Workspace"]
