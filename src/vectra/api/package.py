"""Typed access to a package in a resolved Conan graph."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from .errors import InvalidPackage
from .fields import Artifact, Metadata

if TYPE_CHECKING:
    from .records import JSON, Record, Ref


@dataclass(frozen=True)
class Result:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    external_outputs: frozenset[str] = field(default=frozenset(), kw_only=True)
    _origin: object | None = field(default=None, repr=False, compare=False, kw_only=True)
    _package: type[Package] | None = field(default=None, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.external_outputs - self.outputs.keys():
            raise InvalidPackage("External outputs must be declared in the result")
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Outputs require non-empty string roles")


class GitSources:
    """Expose the Git checkout as a named result field."""

    def __init__(self, *, optional: bool = False) -> None:
        self.optional = optional

    def __set_name__(self, owner: type[Package], name: str) -> None:
        owner._source_policy = "optional" if self.optional else "required"

    def __get__(self, instance: Package | None, owner: type[Package]) -> Path | None:
        if instance is None:
            return None
        path = instance._contents().source
        if path is None and not self.optional:
            raise InvalidPackage(
                f"Fetch {instance.ref} using with_sources=True to read Git sources"
            )
        if path is not None and instance.is_editable:
            for directory in (path, *path.parents):
                if (directory / ".git").exists():
                    return directory
        return path


class Package:
    """A versioned consumer view of a package and its declared artifacts."""

    schema_id: ClassVar[str]
    schema_version: ClassVar[str]
    _source_policy: ClassVar[Literal["none", "optional", "required"]] = "none"
    _external_roles: ClassVar[frozenset[str]] = frozenset()
    _artifacts: ClassVar[Mapping[str, Artifact]] = {}
    _metadata_fields: ClassVar[Mapping[str, Metadata[Any]]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if {"required_outputs", "external_outputs"} & vars(cls).keys():
            raise InvalidPackage("Declare files with Artifact() or Artifact(external=True)")
        cls._check_field_names()
        artifacts: dict[str, Artifact] = {}
        fields: dict[str, Metadata[Any]] = {}
        members = (vars(base).items() for base in reversed(cls.__mro__))
        for name, value in chain.from_iterable(members):
            if isinstance(value, Artifact):
                value._check_declaration(name, artifacts.get(name))
                artifacts[name] = value
            elif isinstance(value, Metadata):
                value._check_declaration(fields.get(name))
                fields[name] = value
        cls._artifacts = artifacts
        cls._metadata_fields = fields
        cls._external_roles = frozenset(a.role for a in artifacts.values() if a.external)
        if (
            len({a.role for a in artifacts.values()}) != len(artifacts)
            or fields.keys() & artifacts.keys()
        ):
            raise InvalidPackage(f"Conflicting package fields on {cls.__name__}")

    @classmethod
    def _check_field_names(cls) -> None:
        reserved = (
            vars(Package).keys()
            | Package.__annotations__.keys()
            | {"published_schema_id", "published_schema_version"}
        )
        seen: dict[str, object] = {}
        members = (vars(base).items() for base in cls.__mro__)
        for name, value in chain.from_iterable(members):
            visible = seen.setdefault(name, value)
            if not isinstance(value, (Artifact, Metadata, GitSources)):
                continue
            if name in reserved or name.startswith("_"):
                raise InvalidPackage(f"Reserved package field {cls.__name__}.{name}")
            if type(visible) is not type(value):
                raise InvalidPackage(f"Cannot shadow inherited field {cls.__name__}.{name}")

    @classmethod
    def create(cls, **values: object) -> Result:
        """Prepare a result from declared Python fields and validate it before publication."""

        unknown = values.keys() - cls._artifacts.keys() - cls._metadata_fields.keys()
        if unknown:
            raise InvalidPackage(f"Unknown fields on {cls.__name__}: {sorted(unknown)}")
        outputs: dict[str, Path] = {}
        for name, artifact in cls._artifacts.items():
            value = values.get(name)
            if not isinstance(value, Path):
                raise InvalidPackage(f"Artifact {name!r} requires a Path")
            outputs[artifact.role] = value
        metadata = {
            name: field._serialize(values, cls.__name__)
            for name, field in cls._metadata_fields.items()
        }
        return Result(outputs, metadata, external_outputs=cls._external_roles, _package=cls)

    def __init__(self, record: Record) -> None:
        self._check_input(record)
        self._record = record
        self._load: Callable[[], Record] | None = None
        self._roles: Mapping[str, object] | None = None
        if record.schema_id and isinstance(record.payload, Mapping) and "outputs" in record.payload:
            roles = record.payload["outputs"]
            if not isinstance(roles, Mapping):
                raise InvalidPackage(f"{record.ref} has invalid output metadata")
            self._roles = roles
        self.published_schema_id = record.schema_id
        self.published_schema_version = record.schema_version

    @classmethod
    def _check_input(cls, record: Record) -> None:
        if cls is not Package:
            cls.check_schema(record)
        if cls._source_policy == "required" and not record.has_source:
            raise InvalidPackage(f"Missing Git sources for {record.ref}")

    @classmethod
    def _schema(cls) -> tuple[str, str]:
        """Each concrete reader chooses its format explicitly, even when inheriting fields."""
        from .._internal.packages.metadata import result_schema, result_schema_id

        version = result_schema(getattr(cls, "schema_version", None), cls.__name__)
        return result_schema_id(vars(cls).get("schema_id"), cls.__name__), version

    @classmethod
    def check_schema(cls, record: Record) -> None:
        """Accept any minor of the same format and major, without fetching artifacts."""
        from .._internal.packages.metadata import result_schema

        schema_id, expected = cls._schema()
        published = result_schema(record.schema_version, record.ref)
        if record.schema_id != schema_id:
            raise InvalidPackage(
                f"Incompatible schema_id for {record.ref}: published {record.schema_id!r}, "
                f"{cls.__name__} expects {schema_id!r}"
            )
        major = expected.partition(".")[0]
        if published.partition(".")[0] != major:
            raise InvalidPackage(
                f"Incompatible result schema for {record.ref}: "
                f"published {published}, {cls.__name__} supports {major}.x"
            )

    @classmethod
    def _validate_outputs(
        cls, owner: str, outputs: Mapping[str, Path], metadata: JSON, external: frozenset[str]
    ) -> None:
        """Apply the same artifact contract to local and published runs."""
        missing = {a.role for a in cls._artifacts.values()} - outputs.keys()
        if missing:
            names = ", ".join(sorted(missing))
            raise InvalidPackage(f"Package {owner} is missing outputs: {names}")
        external |= cls._external_roles
        for role, path in outputs.items():
            if role in external and not path.is_absolute():
                raise InvalidPackage(f"External output {role!r} requires an absolute path")
            if role not in external and not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role!r} is not a regular file: {path}")

        for item in cls._metadata_fields.values():
            item.read(metadata, owner)

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def is_editable(self) -> bool:
        return self._record.is_editable

    @property
    def package_id(self) -> str | None:
        """Selected Conan configuration, when available without a new resolution."""
        return self._record.package_id

    @property
    def options(self) -> Mapping[str, str] | None:
        """Resolved options, or None for a record without a Conan selection."""
        return self._record.options

    @property
    def payload(self) -> JSON:
        """Immutable flow-specific metadata, also available before fetching files."""
        return self._record.payload

    @property
    def file_names(self) -> tuple[str, ...]:
        """Published file names, including external artifacts, before download."""
        return self._record.file_names

    @property
    def has_source(self) -> bool:
        """Whether the recipe declares a source checkout."""
        return self._record.has_source

    def _contents(self) -> Record:
        if self._load is not None:
            self._record = self._load()
            self._load = None
        return self._record

    @property
    def files(self) -> Mapping[str, Path]:
        return self._contents().files

    def _filename(self, name: str) -> str | None:
        if self._roles is None:
            return name
        value = self._roles.get(name, None if self._artifacts else name)
        return value if isinstance(value, str) else None

    def has_output(self, name: str) -> bool:
        """Check the artifact using metadata without fetching any files."""
        return self._filename(name) in self._record.file_names

    def file(self, name: str) -> Path:
        """Read a declared artifact role or a published filename."""
        filename = self._filename(name)
        if filename is None or filename not in self.files:
            raise InvalidPackage(f"Package {self.ref} does not provide {name}")
        return self.files[filename]
