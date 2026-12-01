"""Small wrappers around native workspace registration and repository opening."""

from __future__ import annotations

from pathlib import Path

from .._internal.recipe import LocalRecipe
from .._internal.references import to_conan_reference
from .catalog import Catalog
from .errors import InvalidPackage
from .records import LocalRecord, Ref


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
            for ref, path in self._catalog._client.workspace_members(self.path.parent).items()
        }

    def init(self) -> None:
        self._catalog._client.run("workspace", "init", str(self.path.parent))

    def add(
        self,
        directory: str | Path,
        *,
        record: LocalRecord | None = None,
        dependencies: tuple[Ref, ...] = (),
    ) -> None:
        """Prepare a missing recipe from an optional record, then register the directory."""
        source = Path(directory).expanduser().resolve()
        if record is not None:
            LocalRecipe(record, tuple(map(to_conan_reference, dependencies))).write_editable(source)
        elif dependencies:
            raise InvalidPackage("Dependencies require a local record")
        self.init()
        self._catalog._client.run("workspace", "add", str(source), workspace=self.path.parent)

    def open(self, ref: Ref, *, directory: str | Path | None = None) -> Path:
        """Obtain the repository through Conan, add one recipe, then register the directory."""
        source = (
            Path(directory).expanduser().resolve()
            if directory
            else (self.path.parent.parent / f"{ref.package_name}-{ref.version}")
        )
        if not (source / "conanfile.py").exists():
            recipe = self._catalog._package(ref).recipe()
            if not recipe.has_source:
                raise InvalidPackage("The package has no repository source")
            declarations = self._catalog._client.recipe_requirements(recipe.directory)
            requirements = tuple(str(Ref(value)) for value in declarations)
            self._catalog._client.open_sources(recipe.reference, source)
            record = LocalRecord(
                recipe.record.ref.without_revision(),
                recipe.record.payload,
                source=source,
                files={name: source / "artifacts" / name for name in recipe.record.file_names},
            )
            LocalRecipe(record, requirements).write_editable(source)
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
