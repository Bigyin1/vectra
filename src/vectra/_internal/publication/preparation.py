"""Capture and validate the files of a single Conan export."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from frozendict import frozendict

from ...api.errors import Conflict, InvalidPackage
from ...api.records import JSON, Ref
from ..conan.metadata import Documents
from ..packages.history import History
from ..packages.metadata import BinaryResult, InterfaceData, PackageMetadata, RecipeSpec


@dataclass
class PackageInput:
    """Inputs prepared for one Conan export."""

    ref: Ref
    payload: JSON = None
    source: Path | None = None
    files: dict[str, Path] = field(default_factory=dict)
    external_names: frozenset[str] = frozenset()
    interfaces: dict[str, InterfaceData] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    roles: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def map_artifacts(self, *, generated: bool) -> None:
        """Resolve role names once and share files across interface descriptors."""
        if not generated:
            return
        # Multiple interface roles can refer to one physical file. Keep explicit
        # paths and external storage independent of bundled output names.
        unique: dict[tuple[Path, bool], str] = {}
        aliases = {
            key: key if "/" in key else unique.setdefault((path, key in self.external_names), key)
            for key, path in self.files.items()
        }
        names = _filenames({k: v for k, v in self.files.items() if aliases[k] == k})
        roles = {key: names[alias] for key, alias in aliases.items()}
        self.files = {roles[role]: path for role, path in self.files.items()}
        self.external_names = frozenset(roles[role] for role in self.external_names)
        for key, data in self.interfaces.items():
            names = {role: roles[value] for role, value in data.artifacts.items()}
            self.interfaces[key] = data.model_copy(update={"artifacts": names})

    def _metadata(self) -> dict[str, JSON]:
        return self.metadata().export()

    def metadata(self) -> PackageMetadata:
        if self.external_names - self.files.keys():
            raise InvalidPackage("External artifact names refer to undeclared files")
        metadata = PackageMetadata(
            payload=None
            if self.interfaces
            else json.loads(json.dumps(self.payload, sort_keys=True, allow_nan=False)),
            files=tuple(sorted(self.files.keys() - self.external_names)),
            external_files={name: self.files[name] for name in self.external_names},
            interfaces=self.interfaces,
            tags=self.tags,
        )
        metadata.validate_for(self.ref)
        return metadata


@dataclass(frozen=True)
class ReleaseInputs:
    """The graph selections validated before a release transformation starts."""

    dependencies: tuple[Ref, ...] = ()
    history: History = field(default_factory=History)
    options: tuple[str, ...] = ()
    build: tuple[Ref, ...] = ()
    input_options: Mapping[str, Mapping[str, str | int | bool]] = field(default_factory=dict)
    package_id: str | None = None


@dataclass(frozen=True)
class Publication:
    """An immutable snapshot shared by the standalone recipe's export and package hooks."""

    recipe_file: Path
    ref: Ref
    inputs: ReleaseInputs
    declarations: str
    spec: RecipeSpec
    result: BinaryResult
    source: Path | None
    files: Mapping[str, Path]
    _file_stamps: Mapping[str, tuple[int, int, int, int, int]]

    @classmethod
    def prepare(
        cls,
        recipe_file: Path,
        record: PackageInput,
        inputs: ReleaseInputs,
        *,
        attributes: Mapping[str, object] | None = None,
    ) -> Publication:
        metadata = record.metadata()
        spec, result = RecipeSpec.split(metadata, record.roles)
        source = _local_path(record.source) if record.source is not None else None
        if source is not None and not source.is_dir():
            raise InvalidPackage(f"Git source path must be a repository directory: {source}")
        files = _bundled_files(record)
        return cls(
            recipe_file.resolve(),
            record.ref,
            inputs,
            _declarations(record.ref, attributes or {}),
            spec,
            result,
            source,
            frozendict(files),
            frozendict({name: _file_stamp(path) for name, path in files.items()}),
        )

    def conan_data(self) -> dict[str, object]:
        """Return a fresh mutable copy for Conan's YAML export."""
        data: dict[str, object] = {
            "requires": sorted(map(str, self.inputs.dependencies)),
            "vectra": self.spec.model_dump(mode="json", exclude_defaults=True),
        }
        if self.inputs.build:
            data["build"] = sorted(map(str, self.inputs.build))
        if self.inputs.input_options:
            data["input_options"] = {
                key: dict(sorted(value.items()))
                for key, value in sorted(self.inputs.input_options.items())
            }
        return data

    @property
    def documents(self) -> Documents:
        return Documents(history=self.inputs.history, result=self.result)

    def write_recipe(self, directory: Path) -> Path:
        """Stage a deterministic Conan recipe with only portable declarations."""
        template = Path(__file__).with_name("binary.py").read_text(encoding="utf-8")
        path = directory / "conanfile.py"
        path.write_text(
            template.replace("    # Package declarations", self.declarations), encoding="utf-8"
        )
        return path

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


def _declarations(ref: Ref, attributes: Mapping[str, object]) -> str:
    values = {"name": ref.package_name, "version": ref.version, **attributes}
    try:
        literal = json.loads(json.dumps(values, allow_nan=False))
    except (ValueError, TypeError) as error:
        raise InvalidPackage(f"Expected literal Conan declarations for {ref}") from error
    return "\n".join(f"    {key} = {value!r}" for key, value in literal.items())


def _file_stamp(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


_PUBLICATION: ContextVar[tuple[Path, Publication] | None] = ContextVar(
    "vectra_publication", default=None
)


def require_publication(recipe_folder: Path) -> Publication:
    active = _PUBLICATION.get()
    if active is None or active[0] != recipe_folder.resolve():
        raise InvalidPackage("Use catalog.prepare(recipe).publish() to export a Vectra package")
    return active[1]


@contextmanager
def publishing(publication: Publication, folder: Path | None = None) -> Iterator[None]:
    token = _PUBLICATION.set(((folder or publication.recipe_file.parent).resolve(), publication))
    try:
        yield
    finally:
        _PUBLICATION.reset(token)


def _bundled_files(record: PackageInput) -> dict[str, Path]:
    files: dict[str, Path] = {}
    packaged = record.files.keys() - record.external_names
    for name, path in record.files.items():
        if name in record.external_names:
            continue
        local = _local_path(path)
        if not local.is_file():
            raise InvalidPackage(f"Artifact is not a regular file: {path}")
        if any(str(parent) in packaged for parent in Path(name).parents):
            raise InvalidPackage("Artifact paths cannot overlap")
        files[name] = local
    return files


def _local_path(path: Path) -> Path:
    try:
        return path.expanduser().resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise InvalidPackage(f"Cannot resolve publication input {path}: {exc}") from exc


def _filenames(outputs: Mapping[str, Path]) -> dict[str, str]:
    """Preserve explicit relative paths and disambiguate duplicate basenames."""
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    names = {}
    for role, path in outputs.items():
        if "/" in role:
            names[role] = role
        else:
            names[role] = f"{role}/{path.name}" if qualify else path.name
    if len(set(names.values())) != len(names):
        raise InvalidPackage("Conflicting artifact paths in result")
    return names
