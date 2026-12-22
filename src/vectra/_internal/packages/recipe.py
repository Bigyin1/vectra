"""Read Vectra metadata and materialize cached or editable packages."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import yaml  # type: ignore[import-untyped]
from pydantic import TypeAdapter

from ...api.errors import CatalogError, Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan.client import ConanClient
from ..conan.commands import ConanCommands
from ..conan.graph import ResolvedConanGraph
from ..conan.metadata import Documents
from ..conan.metadata import documents as read_documents
from ..conan.types import NativeNode, NativePackage, is_editable, project_recipe, resolved_options
from .history import History
from .metadata import PackageMetadata, RecipeSpec
from .references import from_conan_reference
from .repository import Repository

if TYPE_CHECKING:
    from ...api.recipes import Input

_EDITABLE_FILES = TypeAdapter(dict[str, str])


class StoredRecipe:
    """Read catalog metadata from a trusted Conan recipe revision."""

    @classmethod
    def selected(
        cls, client: ConanCommands, node: NativeNode, *, refresh: bool = False
    ) -> StoredRecipe:
        package = node.conanfile
        ref = package.ref.repr_notime()
        if package.recipe_folder is None:
            raise InvalidPackage(f"Conan did not provide the recipe directory for {ref}")
        docs = None
        if not is_editable(node) and "vectra" in (package.conan_data or {}):
            if node.binary == "Missing":
                raise InvalidPackage(
                    f"Missing Conan binary for {ref}:{node.pref.package_id} with options "
                    f"{resolved_options(package)}. Publish this configuration or change options."
                )
            docs = read_documents(client, node.pref.repr_notime(), refresh=refresh)
        return cls(Path(package.recipe_folder), reference=ref, node=node, documents=docs)

    def __init__(
        self,
        directory: Path,
        *,
        reference: str,
        node: NativeNode | None = None,
        documents: Documents | None = None,
        binary: str | None = None,
    ) -> None:
        self.reference = reference
        expected = from_conan_reference(reference)
        self.directory = directory
        try:
            self.is_editable = node is not None and is_editable(node)
            self.project = project_recipe(node.conanfile) if node and self.is_editable else None
            data = self._read_data() if node is None else node.conanfile.conan_data or {}
            if not isinstance(data, Mapping):
                raise ValueError("Conan data must be a YAML mapping")
            self.data: Mapping[str, object] = data
            self.native = "vectra" not in data and "requires" not in data
            self.history = documents.history if documents else History()
            metadata = self._metadata(expected, documents)
            if documents and node and self.history.options != resolved_options(node.conanfile):
                raise InvalidPackage(
                    f"Binary options differ from the selected options for {expected}"
                )
            self.bundled_files = metadata.files
            self.paths = (
                _EDITABLE_FILES.validate_python(data.get("files", {})) if self.project else {}
            )
            self.record = Record(
                expected,
                has_source=not self.native and (bool(data.get("scm")) or self.is_editable),
                is_editable=self.is_editable,
                package_id=node.pref.package_id if node and not self.is_editable else None,
                options=resolved_options(node.conanfile) if node else self.history.options,
                binary_ref=binary or (node.pref.repr_notime() if node and documents else None),
                _metadata=metadata,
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

    def _metadata(self, expected: Ref, documents: Documents | None) -> PackageMetadata:
        if self.native or self.is_editable:
            return PackageMetadata.read(self.data)
        spec = RecipeSpec.read(self.data.get("vectra"), expected)
        return spec.bind(documents.result if documents else None)

    @property
    def has_source(self) -> bool:
        return self.record.has_source

    @property
    def repository(self) -> Repository:
        return Repository.from_scm(self.data.get("scm"))

    @property
    def needs_archive(self) -> bool:
        return self.native or bool(self.bundled_files)

    @property
    def inputs(self) -> Mapping[str, Input]:
        return self.project._inputs if self.project else {}

    @property
    def runtime_names(self) -> set[str] | None:
        if self.native or self.is_editable:
            return None
        from ..publication.binary import runtime_refs

        return {ref.partition("/")[0] for ref in runtime_refs(self.data)}

    def install(
        self, client: ConanClient, *, with_sources: bool, binary: str | None = None
    ) -> Record:
        """Check the exact binary before exposing a requested Git checkout."""
        fetch_source = with_sources and self.has_source
        if not self.needs_archive and not fetch_source:
            return self.record._with_contents(binary_ref=binary or self.record.binary_ref)
        options = tuple(
            f"{self.record.ref.package_name}/*:{k}={v}" for k, v in self.history.options.items()
        )
        installed = ResolvedConanGraph(
            client.install(
                (self.reference,),
                {self.reference: fetch_source},
                pinned=binary is not None,
                options=options,
            )
        )
        if self.record.ref in installed.editable_references:
            raise Conflict("Workspace changed; resolve the project again")
        package = installed.package(self.record.ref)
        binary = binary or self.record.binary_ref
        if binary and package.pref.repr_notime() != binary:
            raise Conflict(f"Installed binary differs from the locked result {binary}")
        return self.installed(package, with_sources=fetch_source)

    def installed(self, package: NativePackage, *, with_sources: bool) -> Record:
        """Read paths from the native package, keeping editable paths outside the cache."""
        if self.native and self.is_editable:
            return self.record
        if self.is_editable:
            if package.recipe_folder is None:
                raise CatalogError(f"Working package directory is unavailable for {self.reference}")
            directory = Path(package.recipe_folder)
            working_source = (
                Path(package.folders.source_folder)
                if package.folders.source_folder
                else directory / (package.folders.source or ".")
            ).resolve()
            return self.record._with_contents(
                source=working_source,
                files={
                    name: (
                        directory / Path(self.paths.get(name, f"artifacts/{name}")).expanduser()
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
        binary = package.pref.repr_notime()
        return self._with_files(files)._with_contents(
            source=source,
            files=files,
            binary_ref=binary,
            package_id=package.pref.package_id,
            options=resolved_options(package),
        )

    def _installed_files(self, package: NativePackage) -> dict[str, Path]:
        if not self.needs_archive:
            return {}
        if package.package_folder is None:
            raise CatalogError(f"Package files are unavailable for {self.reference}")
        return self._files_in(Path(package.package_folder))

    def fetch_binary(self, client: ConanClient, binary: str) -> Record:
        """Materialize an already selected binary without installing its dependencies."""
        if not self.needs_archive:
            return self.record._with_contents(binary_ref=binary)
        files = self._files_in(client.download_binary(binary))
        return self._with_files(files)._with_contents(files=files, binary_ref=binary)

    def _with_files(self, files: Mapping[str, Path]) -> Record:
        if self.native:
            return replace(self.record, file_names=tuple(files))
        return self.record

    def _files_in(self, package_folder: Path) -> dict[str, Path]:
        if self.native:
            return {
                path.relative_to(package_folder).as_posix(): path
                for path in package_folder.rglob("*")
                if path.is_file() and path.name not in {"conanmanifest.txt", "conaninfo.txt"}
            }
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
