"""Common Conan hooks for component packages and downstream stages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.log_sections import error_detail
from ..._internal.packages.graph import Graph
from ..._internal.publication.inputs import PackageInput, publication_for, require_publication
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, ComponentKind, Record, Ref

if TYPE_CHECKING:
    from ..catalog import Catalog


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Each recipe owns its version. Use Conan requires to declare dependencies.
    A project can describe its output files in a YAML manifest.
    """

    output_schema: ClassVar[str | None] = None
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False
    component_kind: ClassVar[ComponentKind | None] = None

    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    @property
    def _package_ref(self) -> Ref:
        """The package coordinates declared by the working recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref(f"{self.name}/{self.version}")

    def _declared_files(self) -> dict[str, Path]:
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if self.track_sources else None,
            files=self._declared_files(),
            component_kind=self.component_kind,
        )

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    def dependency_packages(self, catalog: Catalog) -> dict[Ref, Record]:
        """Resolve the locked graph and fetch artifacts only for direct inputs."""
        graph = self._resolve(catalog)
        return {
            item.ref.without_revision(): graph.artifact(item.ref) for item in graph.dependencies()
        }

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def publish(
        self,
        catalog: Catalog,
        *,
        files: Mapping[str, Path] | None = None,
        payload: JSON = None,
        external_names: frozenset[str] = frozenset(),
    ) -> Record:
        """Publish the declared files or the supplied outputs with their resolved inputs.

        Names in ``external_names`` point to files on shared storage.
        Packaged RTL retains its declared source manifest with supplied outputs.
        """
        record = self._publication_input(payload)
        if self.output_schema:
            if files is not None or external_names:
                raise InvalidPackage("Choose output_schema or explicit publication files")
            self._collect_outputs(record)
        else:
            self._set_publication_files(record, files, external_names)
        validate_release_lockfile(self.lockfile)
        graph = self._resolve(catalog)
        for record_input in graph.records:
            if record_input.is_editable:
                raise InvalidPackage(f"Publication cannot use editable input {record_input.ref}")
        requirements = tuple(item.ref for item in graph.dependencies())
        return publish(
            catalog,
            Path(self.recipe_folder) / "conanfile.py",
            record,
            dependencies=requirements,
            lockfile=self.lockfile,
        )

    def _collect_outputs(self, record: PackageInput) -> None:
        from ..._internal.publication.outputs import collect_outputs

        if self.output_schema:
            collect_outputs(record, Path(self.recipe_folder), self.output_schema)

    def _set_publication_files(
        self,
        record: PackageInput,
        files: Mapping[str, Path] | None,
        external_names: frozenset[str],
    ) -> None:
        if files is not None:
            record.files = dict(files)
        record.external_names = external_names

    def _resolve(self, catalog: Catalog) -> Graph:
        return Graph(
            catalog,
            self._package_ref,
            lockfile=self.lockfile,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )

    def _package_payload(self, payload: JSON = None) -> JSON:
        return self.payload if payload is None else payload

    def init(self) -> None:
        """Expose metadata and local paths for an editable Conan project."""
        data = self.conan_data or {}
        publication = publication_for(Path(self.recipe_folder))
        if publication is not None:
            if self.name is None:
                self.name = publication.record.ref.package_name
            if self.version is None:
                self.version = publication.record.ref.version
            self.conan_data = {**data, "requires": list(publication.requirements)}
            return
        if "requires" in data:
            return
        record = PackageInput(
            self._package_ref,
            self.payload,
            files=self._declared_files(),
            component_kind=self.component_kind,
        )
        self.conan_data = {
            **data,
            "vectra": record._metadata(),
            "files": {name: str(path) for name, path in record.files.items()},
        }

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]

    def export(self) -> None:
        """Write publication metadata directly into Conan's recipe export."""
        publication = require_publication(Path(self.recipe_folder))
        data: dict[str, JSON] = {
            "requires": list(publication.requirements),
            "vectra": publication.metadata,
        }
        if type(self).options:
            data["configurable"] = True
        if (source := publication.record.source) is not None:
            git = Git(self, str(source))
            url, commit = git.get_url_and_commit(repository=True)
            root = Path(git.get_repo_root()).resolve()
            recipe = publication.recipe_file.parent
            directory = recipe if recipe.is_relative_to(root) else source
            data["scm"] = {
                "url": url,
                "commit": commit,
                "recipe_dir": directory.relative_to(root).as_posix(),
            }
        update_conandata(self, data)

    def source(self) -> None:
        """Retrieve the published Git checkout when Conan requests sources."""
        if not (self.conan_data or {}).get("scm"):
            return
        try:
            Git(self, "source").checkout_from_conandata_coordinates()
        except Exception as error:
            # Conan can drop the recipe name for hooks inherited outside conanfile.py.
            detail = error_detail(error)
            if not isinstance(error, ConanException):
                detail = f"{type(error).__name__}: {detail}"
            raise ConanException(
                f"Git checkout failed for {self.ref.repr_notime()}: {detail}"
            ) from error

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")
