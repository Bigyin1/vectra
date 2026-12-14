"""Prepare file outputs and publish them through the authored Conan recipe."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast

from ..api.errors import Conflict, InvalidPackage
from ..api.records import (
    JSON,
    Record,
    Ref,
    _validate_external_files,
    _validate_lineage,
)
from .conan import registry
from .conan.types import NativeGraph
from .packages.recipe import StoredRecipe, _validate_packaged_name

if TYPE_CHECKING:
    from ..api.catalog import Catalog
    from ..api.records import ComponentKind

log = logging.getLogger(__name__)


@dataclass
class PackageInput:
    """Inputs prepared for one Conan export."""

    ref: Ref
    payload: JSON = None
    source: Path | None = None
    files: dict[str, Path] = field(default_factory=dict)
    external_names: frozenset[str] = frozenset()
    component_kind: ComponentKind | None = None
    primary_ref: Ref | None = None

    @property
    def _packaged_files(self) -> dict[str, Path]:
        return {name: path for name, path in self.files.items() if name not in self.external_names}

    def _metadata(self) -> dict[str, JSON]:
        if self.external_names - self.files.keys():
            raise InvalidPackage("External artifact names refer to undeclared files")
        packaged = self._packaged_files
        external = {name: self.files[name] for name in self.external_names}
        _validate_external_files(external, packaged)
        _validate_lineage(self.ref, self.component_kind, self.primary_ref)
        value: dict[str, JSON] = {"payload": self.payload}
        if self.component_kind is not None:
            value["component_kind"] = self.component_kind.value
        if self.primary_ref is not None:
            value["primary_ref"] = str(self.primary_ref)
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


@contextmanager
def publishing(publication: Publication) -> Iterator[None]:
    token = _PUBLICATION.set(publication)
    try:
        yield
    finally:
        _PUBLICATION.reset(token)


def publish(
    catalog: Catalog,
    recipe_file: Path,
    record: PackageInput,
    *,
    dependencies: tuple[Ref, ...],
    lockfile: Path,
) -> Record:
    remote = catalog._client.require_remote()
    log.info("Preparing %s for publication to %s", record.ref, remote)
    publication = Publication(
        recipe_file.resolve(), _prepare(record), tuple(map(str, dependencies))
    )
    log.debug(
        "Package %s has %d bundled files, %d external files, and %d pinned requirements",
        record.ref,
        len(publication.files),
        len(record.external_names),
        len(publication.requirements),
    )
    with publishing(publication), TemporaryDirectory(prefix="vectra-publish-") as temporary:
        native = catalog._client.export_package(
            publication.recipe_file, lockfile=lockfile, output=Path(temporary)
        )
    return _upload(catalog, native)


def _upload(catalog: Catalog, native: NativeGraph) -> Record:
    client = catalog._client
    reference = native.root.ref
    if reference is None:
        raise InvalidPackage("Conan did not return the exported recipe reference")
    pinned = reference.repr_notime()
    stored = StoredRecipe(client.cache_path(pinned), reference=pinned)
    installed = stored.installed(native.root.conanfile, with_sources=False)
    binary = native.root.pref.repr_notime()
    logical_ref = installed.ref.without_revision()
    revisions = registry.list_packages(client, f"{logical_ref}#*")
    accepted = (
        registry.list_packages(client, f"{pinned}:{native.root.pref.package_id}#*").get(pinned, ())
        if pinned in revisions
        else ()
    )
    other_recipe_exists = bool(revisions.keys() - {pinned}) and not installed._is_rtl_primary
    if other_recipe_exists or (accepted and accepted != (binary,)):
        # Preserve a binary that was already published, including when inspecting an old registry.
        if binary not in accepted:
            client.run("remove", binary, "--confirm")
        raise Conflict(f"A different release is already published for {logical_ref}")
    if accepted:
        log.info("Using the already published package %s", logical_ref)
    else:
        log.debug("Uploading Conan binary %s", binary)
        client.upload(binary)
        log.info("Published %s to %s", logical_ref, client.remote)
    return installed


def _prepare(record: PackageInput) -> PackageInput:
    files: dict[str, Path] = {}
    for name, path in record._packaged_files.items():
        local = _local_path(path)
        if not local.is_file():
            raise InvalidPackage(f"Artifact is not a regular file: {path}")
        if any(name.startswith(other + "/") or other.startswith(name + "/") for other in files):
            raise InvalidPackage("Artifact paths cannot overlap")
        files[name] = local
    source = record.source
    if source is not None:
        source = _local_path(source)
        if not source.is_dir():
            raise InvalidPackage("Git source path must be a repository directory")
    return replace(record, source=source, files={**record.files, **files})


def _local_path(path: Path) -> Path:
    try:
        return path.expanduser().resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise InvalidPackage(f"Publication input does not exist: {path}") from exc
