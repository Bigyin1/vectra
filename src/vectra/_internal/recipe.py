"""Prepared local recipes and validated recipes obtained from Conan."""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast

import yaml  # type: ignore[import-untyped]

from ..api.errors import CatalogError, Conflict, InvalidPackage
from ..api.records import ComponentKind, LocalRecord, Record, Ref
from .references import from_conan_reference
from .types import NativePackage


class Publication:
    """Prepare Conan export metadata and the files for the package hook."""

    def __init__(
        self, recipe_file: Path, record: LocalRecord, requirements: tuple[str, ...]
    ) -> None:
        self.recipe_file = recipe_file
        self.record = record
        self.requirements = tuple(sorted(requirements))
        self.metadata = record._metadata()
        self.files = record._packaged_files
        for name in self.files:
            _validate_packaged_name(name)
        self._file_stamps = {name: _file_stamp(path) for name, path in self.files.items()}

    def copy_files(self, directory: Path) -> None:
        directory = directory.resolve()
        for name, path in self.files.items():
            destination = directory / name
            if not destination.resolve().is_relative_to(directory):
                raise InvalidPackage("Artifact would escape the package directory")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            if _file_stamp(path) != self._file_stamps[name]:
                raise Conflict(f"Artifact changed during publication: {path}")


def _file_stamp(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _validate_packaged_name(name: str) -> None:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise InvalidPackage("Artifact would escape the package directory")


_PUBLICATION: ContextVar[Publication | None] = ContextVar("vectra_publication", default=None)


def publication_for(recipe_folder: Path) -> Publication | None:
    publication = _PUBLICATION.get()
    if publication is not None and publication.recipe_file.parent == recipe_folder.resolve():
        return publication
    return None


@contextmanager
def publishing(publication: Publication) -> Iterator[None]:
    token = _PUBLICATION.set(publication)
    try:
        yield
    finally:
        _PUBLICATION.reset(token)


@dataclass(frozen=True)
class Repository:
    url: str
    commit: str
    recipe_dir: PurePosixPath

    @classmethod
    def from_scm(cls, scm: object) -> Repository:
        if not scm:
            raise InvalidPackage("The package has no repository source")
        if not isinstance(scm, Mapping):
            raise InvalidPackage("Invalid repository coordinates")
        url, commit = scm.get("url"), scm.get("commit")
        if not isinstance(url, str) or not url or not isinstance(commit, str) or not commit:
            raise InvalidPackage("Invalid repository coordinates")
        directory = scm.get("recipe_dir", ".")
        if not isinstance(directory, str) or "\\" in directory:
            raise InvalidPackage("Invalid recipe directory in repository source")
        recipe_dir = PurePosixPath(directory)
        if recipe_dir.is_absolute() or ".." in recipe_dir.parts:
            raise InvalidPackage("Recipe directory must stay inside the repository")
        return cls(url, commit, recipe_dir)

    @property
    def checkout_name(self) -> str:
        key = hashlib.sha256(f"{self.url}\n{self.commit}".encode()).hexdigest()[:16]
        return f"checkout-{key}"

    def recipe_directory(self, checkout: Path) -> Path:
        root = checkout.resolve()
        path = (root / self.recipe_dir).resolve()
        if not path.is_relative_to(root):
            raise InvalidPackage("Recipe directory must stay inside the repository")
        return path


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
        component_kind, primary_ref = self._read_lineage(value)
        return Record(
            expected,
            value["payload"],
            component_kind=component_kind,
            primary_ref=primary_ref,
            file_names=self._read_file_names(value.get("files", [])),
            has_source=has_source,
            _external_files=self._read_external_files(value.get("external_files", {})),
            _is_editable=self.is_editable,
        )

    @staticmethod
    def _read_lineage(value: Mapping[str, object]) -> tuple[ComponentKind | None, Ref | None]:
        kind = value.get("component_kind")
        primary = value.get("primary_ref")
        if primary is not None and not isinstance(primary, str):
            raise ValueError("Primary package reference must be a string")
        return (
            ComponentKind(kind) if kind is not None else None,
            Ref(primary) if primary is not None else None,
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

    def installed(self, package: NativePackage, *, with_sources: bool) -> Record:
        """Read paths from the native package, keeping editable paths outside the cache."""
        if self.is_editable:
            if package.recipe_folder is None:
                raise CatalogError("Working package directory is unavailable")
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
                    for name in self.record._packaged_names
                },
            )
        files = self._installed_files(package)
        source = None
        if with_sources:
            if package.folders.source_folder is None:
                raise CatalogError("Package source directory is unavailable")
            source = Path(package.folders.source_folder) / "source"
        binary = package.pref.repr_notime() if self.record._packaged_names else None
        return self.record._with_contents(source=source, files=files, binary_ref=binary)

    def _installed_files(self, package: NativePackage) -> dict[str, Path]:
        if not self.record._packaged_names:
            return {}
        if package.package_folder is None:
            raise CatalogError("Package files are unavailable")
        return self._files_in(Path(package.package_folder))

    def artifact(self, package_folder: Path, binary_ref: str) -> Record:
        return self.record._with_contents(
            files=self._files_in(package_folder), binary_ref=binary_ref
        )

    def _files_in(self, package_folder: Path) -> dict[str, Path]:
        folder = package_folder / "artifacts"
        files = {name: folder / name for name in self.record._packaged_names}
        if any(not path.is_file() for path in files.values()):
            raise InvalidPackage("Installed package is missing a declared file")
        return files

    def _read_data(self) -> object:
        try:
            return yaml.safe_load((self.directory / "conandata.yml").read_text())
        except FileNotFoundError:
            return {}
