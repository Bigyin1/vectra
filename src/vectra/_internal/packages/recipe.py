"""Read Vectra metadata and materialize cached or editable packages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml  # type: ignore[import-untyped]
from pydantic import TypeAdapter, ValidationError

from ..conan.types import NativeNode, NativePackage
from ..errors import CatalogError, InvalidPackage
from .records import ArtifactRoles, Record, Ref, _validate_packaged_name, package_types
from .references import from_conan_reference
from .repository import Repository

if TYPE_CHECKING:
    from ..conan.client import ConanClient
    from .records import JSON


_ROLES = TypeAdapter(ArtifactRoles)


def published_artifacts(metadata: object) -> ArtifactRoles:
    """Describe published outputs without resolving local installation paths."""
    if not isinstance(metadata, Mapping):
        return {}
    try:
        roles = _ROLES.validate_python(metadata.get("roles", {}), strict=True)
        external = StoredRecipe._read_external_files(metadata.get("external_files", {}))
        if not roles:
            files = StoredRecipe._read_file_names(metadata.get("files", []))
            roles = {name: [name] for name in (*files, *external)}
    except ValueError as error:
        raise InvalidPackage(f"Invalid published artifacts: {error}") from error
    for role, selection in roles.items():
        if isinstance(selection, list):
            roles[role] = [str(external.get(name, name)) for name in selection]
    return roles


class StoredRecipe:
    """Read catalog metadata from a trusted Conan recipe revision."""

    def __init__(
        self,
        directory: Path,
        *,
        reference: str,
        conan_data: Mapping[str, object] | None = None,
        is_editable: bool = False,
    ) -> None:
        self.reference = reference
        expected = from_conan_reference(reference)
        self.directory = directory
        try:
            self.is_editable = is_editable
            data = self._read_data() if conan_data is None else conan_data
            if not isinstance(data, Mapping):
                raise ValueError("Conan data must be a YAML mapping")
            metadata = data.get("vectra")
            if not isinstance(metadata, dict):
                raise ValueError("Vectra metadata must be a mapping")
            self._data = data
            self._metadata: Mapping[str, JSON] = metadata
            self.record = self._read_record(
                expected, has_source=bool(data.get("scm")) or self.is_editable
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            InvalidPackage,
            yaml.YAMLError,
        ) as exc:
            raise InvalidPackage(f"Invalid catalog recipe for {expected}: {exc}") from exc

    @classmethod
    def from_node(cls, node: NativeNode) -> StoredRecipe:
        """Reuse the recipe metadata Conan has already read."""
        from ...api import PackageRecipe

        package = node.conanfile
        if node.ref is None or package.recipe_folder is None:
            raise InvalidPackage(f"Missing Conan recipe information for {node.ref}")
        data = package.conan_data or {}
        editable = node.recipe == "Editable"
        if editable and isinstance(package, PackageRecipe):
            outputs = package._publication_input(editable=True)
            data = {
                **data,
                "vectra": outputs._metadata(),
                "files": {key: str(path) for key, path in outputs.files.items()},
            }
        return cls(
            Path(package.recipe_folder),
            reference=node.ref.repr_notime(),
            conan_data=data,
            is_editable=editable,
        )

    @property
    def requirements(self) -> tuple[Ref, ...]:
        """Direct host requirements recorded at publication, without executing the recipe."""
        refs = self._data.get("requires")
        if not isinstance(refs, list) or not all(isinstance(item, str) for item in refs):
            raise InvalidPackage(f"Missing or invalid published requirements for {self.reference}")
        return tuple(Ref(item) for item in refs)

    @property
    def has_source(self) -> bool:
        return self.record.has_source

    @property
    def repository(self) -> Repository:
        return Repository.from_scm(self._data.get("scm"))

    @property
    def artifacts(self) -> ArtifactRoles:
        return published_artifacts(self._metadata)

    @property
    def roles(self) -> ArtifactRoles:
        """Read artifact roles from the recipe only when preparing tool inputs."""
        try:
            return _ROLES.validate_python(self._metadata.get("roles", {}), strict=True)
        except ValidationError as error:
            raise InvalidPackage(f"Invalid artifact roles for {self.record.ref}") from error

    def _read_record(self, expected: Ref, *, has_source: bool) -> Record:
        value = self._metadata
        if any(name in value for name in ("source", "source_path", "scm")):
            raise ValueError("Git source must be stored in Conan SCM metadata")
        if "pkg_types" not in value:
            raise InvalidPackage(
                "Missing package types. Republish the package with explicit pkg_types."
            )
        return Record(
            expected,
            value["payload"],
            pkg_types=package_types(value["pkg_types"]),
            file_names=self._read_file_names(value.get("files", [])),
            has_source=has_source,
            _external_files=self._read_external_files(value.get("external_files", {})),
            _is_editable=self.is_editable,
        )

    @staticmethod
    def _read_file_names(names: object) -> tuple[str, ...]:
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise ValueError("Package files must be a list of stored names")
        for name in names:
            _validate_packaged_name(name)
        return tuple(names)

    @staticmethod
    def _read_external_files(value: object) -> dict[str, Path]:
        if not isinstance(value, dict):
            raise ValueError("External files must be a mapping")
        files = {}
        for name, path in value.items():
            if not isinstance(name, str) or not isinstance(path, str):
                raise ValueError("External file names and paths must be strings")
            files[name] = Path(path)
        return files

    def installed(
        self, package: NativePackage, *, source_client: ConanClient | None = None
    ) -> Record:
        """Read paths from the native package, keeping editable paths outside the cache."""
        if self.is_editable:
            if package.recipe_folder is None:
                raise CatalogError(f"Working package directory is unavailable for {self.reference}")
            directory = Path(package.recipe_folder)
            working_source = (
                Path(package.folders.source_folder)
                if package.folders.source_folder
                else directory / (package.folders.source or ".")
            ).resolve()
            paths = cast(Mapping[str, str], self._data.get("files", {}))
            return self.record._with_contents(
                source=working_source,
                is_editable=True,
                files={
                    name: (
                        directory / Path(paths.get(name, f"artifacts/{name}")).expanduser()
                    ).resolve()
                    for name in self.record._packaged_names
                },
            )
        files = self._files_in(self.artifact_root(package)) if self.record._packaged_names else {}
        source = None
        if source_client is not None:
            # Conan sets source_folder only on the first node of a shared binary.
            folder = package.folders.source_folder or source_client.cache_path(
                self.reference, source=True
            )
            source = Path(folder) / "source"
        binary = package.pref.repr_notime()
        return self.record._with_contents(source=source, files=files, binary_ref=binary)

    def artifact_root(self, package: NativePackage) -> Path:
        """Resolve the base for output paths in a workspace or installed binary."""
        if self.is_editable:
            return self.directory.resolve()
        if package.package_folder is None:
            raise CatalogError(f"Package files are unavailable for {self.reference}")
        return Path(package.package_folder) / "artifacts"

    def artifact_directory(self, package: NativePackage, name: str) -> Path:
        """Resolve a declared directory from the workspace or the installed binary."""
        _validate_packaged_name(name)
        return self.artifact_root(package) / name

    def artifact(self, package_folder: Path, binary_ref: str) -> Record:
        return self.record._with_contents(
            files=self._files_in(package_folder / "artifacts"), binary_ref=binary_ref
        )

    def _files_in(self, folder: Path) -> dict[str, Path]:
        files = {name: folder / name for name in self.record._packaged_names}
        for path in files.values():
            if not path.is_file():
                raise InvalidPackage(
                    f"Installed package {self.reference} is missing a declared file: {path}"
                )
        return files

    def _read_data(self) -> object:
        try:
            return yaml.safe_load((self.directory / "conandata.yml").read_text())
        except FileNotFoundError:
            return {}
