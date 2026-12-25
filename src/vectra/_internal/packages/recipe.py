"""Read Vectra metadata and materialize cached or editable packages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml  # type: ignore[import-untyped]
from pydantic import TypeAdapter, ValidationError

from ..conan.types import NativeNode, NativePackage
from ..errors import CatalogError, InvalidPackage
from .artifacts import ArtifactData, Artifacts
from .records import JSON, Record, Ref, package_types
from .references import from_conan_reference
from .repository import Repository

if TYPE_CHECKING:
    from ..conan.client import ConanClient


_ARTIFACTS = TypeAdapter(ArtifactData)


def read_artifacts(metadata: Mapping[str, object], reference: str) -> Artifacts:
    """Parse the same declarations for recipe inspection and installed packages."""
    try:
        data = _ARTIFACTS.validate_python(metadata, strict=True)
    except ValidationError as error:
        raise InvalidPackage(f"Invalid published artifacts for {reference}: {error}") from error
    external = {name: Path(path) for name, path in data.get("external_files", {}).items()}
    return Artifacts.declare(data.get("files", []), external, data.get("roles", {}))


def artifact_root(package: NativePackage, record: Record) -> Path:
    """Resolve the base for output paths in a workspace or installed binary."""
    if record.is_editable and package.recipe_folder is not None:
        return Path(package.recipe_folder).resolve()
    if package.package_folder is None:
        raise CatalogError(f"Package files are unavailable for {record.ref}")
    return Path(package.package_folder) / "artifacts"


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
            data = self._read_data() if conan_data is None else conan_data
            if not isinstance(data, Mapping):
                raise ValueError("Conan data must be a YAML mapping")
            metadata = data.get("vectra")
            if not isinstance(metadata, dict):
                raise ValueError("Vectra metadata must be a mapping")
            self._data = data
            self.record = self._read_record(expected, metadata, editable=is_editable)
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

    def _read_record(self, expected: Ref, value: Mapping[str, object], *, editable: bool) -> Record:
        if any(name in value for name in ("source", "source_path", "scm")):
            raise ValueError("Git source must be stored in Conan SCM metadata")
        if "pkg_types" not in value:
            raise InvalidPackage(
                "Missing package types. Republish the package with explicit pkg_types."
            )
        return Record(
            expected,
            cast(JSON, value["payload"]),
            pkg_types=package_types(value["pkg_types"]),
            artifacts=read_artifacts(value, self.reference),
            has_source=bool(self._data.get("scm")) or editable,
            is_editable=editable,
        )

    def installed(
        self, package: NativePackage, *, source_client: ConanClient | None = None
    ) -> Record:
        """Attach cached artifact paths and an optional Git checkout."""
        source = None
        if source_client is not None:
            # Conan sets source_folder only on the first node of a shared binary.
            folder = package.folders.source_folder or source_client.cache_path(
                self.reference, source=True
            )
            source = Path(folder) / "source"
        files = {}
        if self.record.artifacts.packaged:
            files = self.record.artifacts.cached_files(
                artifact_root(package, self.record), self.reference
            )
        return self.record.with_contents(
            source=source, files=files, binary_ref=package.pref.repr_notime()
        )

    def artifact(self, package_folder: Path, binary_ref: str) -> Record:
        files = self.record.artifacts.cached_files(package_folder / "artifacts", self.reference)
        return self.record.with_contents(files=files, binary_ref=binary_ref)

    def _read_data(self) -> object:
        try:
            return yaml.safe_load((self.directory / "conandata.yml").read_text())
        except FileNotFoundError:
            return {}


def read_node(node: NativeNode, client: ConanClient, *, installed: bool = False) -> Record:
    """Read the selected recipe, attaching cached paths only after Conan installation."""
    package = node.conanfile
    if node.ref is None or package.recipe_folder is None:
        raise InvalidPackage(f"Missing Conan recipe information for {node.ref}")
    directory = Path(package.recipe_folder)
    reference = node.ref.repr_notime()
    if node.recipe == "Editable":
        record = _workspace(package, directory, reference)
        if record.source and record.source.is_relative_to(client.cache_directory):
            raise InvalidPackage("Working package sources point into package storage")
        return record
    recipe = StoredRecipe(directory, reference=reference, conan_data=package.conan_data or {})
    if not installed:
        return recipe.record
    return recipe.installed(package, source_client=client if recipe.has_source else None)


def _workspace(package: NativePackage, directory: Path, reference: str) -> Record:
    """Use local output paths directly, even before the producer has built them."""
    from ...api import PackageRecipe

    folders = package.folders
    source = (
        Path(folders.source_folder)
        if folders.source_folder
        else directory / (folders.source or ".")
    )
    if isinstance(package, PackageRecipe):
        outputs = package._publication_input(editable=True)
        record = Record(
            from_conan_reference(reference),
            outputs.payload,
            pkg_types=outputs.pkg_types,
            artifacts=outputs.artifacts(),
            has_source=True,
            is_editable=True,
        )
        paths: Mapping[str, str | Path] = outputs.files
    else:
        data = package.conan_data or {}
        record = StoredRecipe(
            directory, reference=reference, conan_data=data, is_editable=True
        ).record
        paths = cast(Mapping[str, str], data.get("files", {}))
    files = {
        name: (directory / Path(paths.get(name, f"artifacts/{name}")).expanduser()).resolve()
        for name in record.artifacts.packaged
    }
    return record.with_contents(source=source.resolve(), files=files)
