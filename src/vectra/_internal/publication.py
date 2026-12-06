"""Prepare file outputs and publish them through the authored Conan recipe."""

from __future__ import annotations

import json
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
    JSONSerializable,
    Record,
    Ref,
    _json_payload,
    _validate_external_files,
    _validate_lineage,
)
from .dependency_graph import _graph_recipes
from .graph import ResolvedConanGraph
from .recipe import StoredRecipe, _validate_packaged_name
from .types import NativeGraph

if TYPE_CHECKING:
    from ..api.catalog import Catalog
    from ..api.records import ComponentKind


@dataclass
class PackageInput:
    """Inputs prepared for one Conan export."""

    ref: Ref
    payload: JSON | JSONSerializable = None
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
        value: dict[str, JSON] = {"payload": _json_payload(self.payload)}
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
    dependencies: tuple[Ref, ...] = (),
    lockfile: Path | None = None,
) -> Record:
    client = catalog._client
    client.require_remote()
    if not isinstance(record, PackageInput) or not isinstance(record.ref, Ref):
        raise InvalidPackage("Publication requires a PackageInput with an exact version")
    if record.ref.revision is not None:
        raise InvalidPackage("A local package root must not specify a revision")
    if any(not isinstance(ref, Ref) for ref in dependencies):
        raise InvalidPackage("Dependencies must be Ref values")
    publication = Publication(
        recipe_file.resolve(), _prepare(record), tuple(map(str, dependencies))
    )
    with publishing(publication), TemporaryDirectory(prefix="vectra-publish-") as temporary:
        output = Path(temporary)
        if lockfile is None and dependencies:
            lockfile = output / "conan.lock"
            graph = client.graph(publication.recipe_file, update=client.remote is not None)
            # Validate the selected recipes before exporting the result.
            _graph_recipes(ResolvedConanGraph(graph))
            client.save_lockfile(graph, lockfile)
        native = client.export_package(publication.recipe_file, lockfile=lockfile, output=output)
    return _upload(catalog, publication, native)


def _upload(catalog: Catalog, publication: Publication, native: NativeGraph) -> Record:
    client = catalog._client
    reference = native.root.ref
    if reference is None:
        raise InvalidPackage("Conan did not return the exported recipe reference")
    pinned = reference.repr_notime()
    stored = StoredRecipe(client.cache_path(pinned), reference=pinned)
    installed = stored.installed(native.root.conanfile, with_sources=False)
    binary = native.root.pref.repr_notime()
    try:
        catalog._check_result_publication(installed.ref, publication.record.primary_ref)
        if any(ref != binary for ref in client.binary_references(installed.ref)):
            raise Conflict(f"A different binary is already published for {installed.ref}")
    except Conflict:
        # Remove the rejected export so local installs still resolve the published binary.
        client.run("remove", binary, "--confirm")
        raise
    client.upload(binary)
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
