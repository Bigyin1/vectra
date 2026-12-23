"""Capture and validate the files of a single Conan export."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ..errors import Conflict, InvalidPackage
from ..packages.recipe import _validate_packaged_name
from ..packages.records import (
    JSON,
    ArtifactRoles,
    Ref,
    _validate_external_files,
)

if TYPE_CHECKING:
    from ..packages.records import ComponentKind


@dataclass
class PackageInput:
    """Inputs prepared for one Conan export."""

    ref: Ref
    payload: JSON = None
    source: Path | None = None
    files: dict[str, Path] = field(default_factory=dict)
    external_names: frozenset[str] = frozenset()
    component_kind: ComponentKind | None = None
    roles: ArtifactRoles = field(default_factory=dict)

    @property
    def _packaged_files(self) -> dict[str, Path]:
        return {name: path for name, path in self.files.items() if name not in self.external_names}

    def _metadata(self) -> dict[str, JSON]:
        if self.external_names - self.files.keys():
            raise InvalidPackage("External artifact names refer to undeclared files")
        packaged = self._packaged_files
        external = {name: self.files[name] for name in self.external_names}
        _validate_external_files(external, packaged)
        value: dict[str, JSON] = {"payload": self.payload}
        if self.component_kind is not None:
            value["component_kind"] = self.component_kind.value
        if self.roles:
            value["roles"] = cast(JSON, self.roles)
        if packaged:
            value["files"] = tuple(sorted(packaged))
        if external:
            value["external_files"] = {name: str(path) for name, path in external.items()}
        return cast(dict[str, JSON], json.loads(json.dumps(value, sort_keys=True, allow_nan=False)))


class Publication:
    """Prepare Conan export metadata and the files for the package hook."""

    def __init__(
        self, recipe_file: Path, record: PackageInput, requirements: tuple[str, ...]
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


_PUBLICATION: ContextVar[Publication | None] = ContextVar("vectra_publication", default=None)


def publication_for(recipe_folder: Path) -> Publication | None:
    publication = _PUBLICATION.get()
    if publication is not None and publication.recipe_file.parent == recipe_folder.resolve():
        return publication
    return None


def require_publication(recipe_folder: Path) -> Publication:
    publication = publication_for(recipe_folder)
    if publication is None:
        raise InvalidPackage("Use 'vectra publish' to export a Vectra package")
    return publication


@contextmanager
def publishing(publication: Publication) -> Iterator[None]:
    token = _PUBLICATION.set(publication)
    try:
        yield
    finally:
        _PUBLICATION.reset(token)


def _prepare(record: PackageInput) -> PackageInput:
    files: dict[str, Path] = {}
    packaged = record._packaged_files
    for name, path in packaged.items():
        local = _local_path(path)
        if not local.is_file():
            raise InvalidPackage(f"Artifact is not a regular file: {path}")
        if any(parent.as_posix() in packaged for parent in Path(name).parents):
            raise InvalidPackage("Artifact paths cannot overlap")
        files[name] = local
    source = record.source
    if source is not None:
        source = _local_path(source)
        if not source.is_dir():
            raise InvalidPackage(f"Git source path must be a repository directory: {source}")
    return replace(record, source=source, files={**record.files, **files})


def _local_path(path: Path) -> Path:
    try:
        return path.expanduser().resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise InvalidPackage(f"Cannot resolve publication input {path}: {exc}") from exc
