"""Read Vectra metadata and materialize cached or editable packages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml  # type: ignore[import-untyped]

from ...api.errors import CatalogError, Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan.client import ConanClient
from ..conan.graph import ResolvedConanGraph
from ..conan.types import NativePackage
from ..publication.binary import pinned_runtime_names
from .metadata import PackageMetadata
from .references import from_conan_reference
from .repository import Repository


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
            self.data: Mapping[str, object] = data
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

    @property
    def has_source(self) -> bool:
        return self.record.has_source

    @property
    def repository(self) -> Repository:
        return Repository.from_scm(self.data.get("scm"))

    def _read_record(self, expected: Ref, *, has_source: bool) -> Record:
        value = self.data.get("vectra")
        if not isinstance(value, dict):
            raise ValueError("Vectra metadata must be a mapping")
        if any(name in value for name in ("source", "source_path", "scm")):
            raise ValueError("Git source must be stored in Conan SCM metadata")
        metadata = PackageMetadata.model_validate(value)
        self.bundled_files = metadata.files
        return Record(
            expected, has_source=has_source, _metadata=metadata, is_editable=self.is_editable
        )

    def install(
        self, client: ConanClient, *, with_sources: bool, binary: str | None = None
    ) -> Record:
        """Check the exact binary before exposing a requested Git checkout."""
        fetch_source = with_sources and self.has_source
        if not self.bundled_files and not fetch_source and not pinned_runtime_names(self.data):
            return self.record._with_contents()
        installed = ResolvedConanGraph(
            client.install(
                (self.reference,), {self.reference: fetch_source}, pinned=binary is not None
            )
        )
        if self.record.ref in installed.editable_references:
            raise Conflict("Workspace changed; resolve the project again")
        package = installed.package(self.record.ref)
        if binary and package.pref.repr_notime() != binary:
            raise Conflict(f"Installed binary differs from the locked result {binary}")
        return self.installed(package, with_sources=fetch_source)

    def installed(self, package: NativePackage, *, with_sources: bool) -> Record:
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
            paths = cast(Mapping[str, str], self.data.get("files", {}))
            return self.record._with_contents(
                source=working_source,
                is_editable=True,
                files={
                    name: (
                        directory / Path(paths.get(name, f"artifacts/{name}")).expanduser()
                    ).resolve()
                    for name in self.bundled_files
                },
            )
        files = self._installed_files(package)
        source = None
        if with_sources:
            if package.folders.source_folder is None:
                raise CatalogError(f"Package source directory is unavailable for {self.reference}")
            source = Path(package.folders.source_folder) / "source"
        binary = (
            package.pref.repr_notime() if self.bundled_files or self.record.schema_version else None
        )
        return self.record._with_contents(source=source, files=files, binary_ref=binary)

    def _installed_files(self, package: NativePackage) -> dict[str, Path]:
        if not self.bundled_files:
            return {}
        if package.package_folder is None:
            raise CatalogError(f"Package files are unavailable for {self.reference}")
        return self._files_in(Path(package.package_folder))

    def fetch_binary(self, client: ConanClient, binary: str) -> Record:
        """Materialize an already selected binary without installing its dependencies."""
        if not self.bundled_files:
            return self.record._with_contents(binary_ref=binary)
        files = self._files_in(client.download_binary(binary))
        return self.record._with_contents(files=files, binary_ref=binary)

    def _files_in(self, package_folder: Path) -> dict[str, Path]:
        folder = package_folder / "artifacts"
        files = {name: folder / name for name in self.bundled_files}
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
