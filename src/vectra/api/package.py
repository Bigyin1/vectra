"""Typed access to a package in a resolved component graph."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from .errors import InvalidPackage
from .fields import Artifact, Metadata

if TYPE_CHECKING:
    from .records import JSON, Record, Ref
    from .runtime import StageResult


class GitSources:
    """Expose the Git checkout as a named result field."""

    def __init__(self, *, optional: bool = False) -> None:
        self.optional = optional

    def __set_name__(self, owner: type[Package], name: str) -> None:
        owner._source_policy = "optional" if self.optional else "required"

    def __get__(self, instance: Package | None, owner: type[Package]) -> Path | None:
        if instance is None:
            return None
        path = instance._record.source
        if path is None and not self.optional:
            raise InvalidPackage(
                f"Fetch {instance.ref} using with_sources=True to read Git sources"
            )
        if path is not None and instance._record.is_editable:
            for directory in (path, *path.parents):
                if (directory / ".git").exists():
                    return directory
        return path


class Package:
    """A versioned consumer view of a package and its declared artifacts."""

    schema_version: ClassVar[str]
    _source_policy: ClassVar[Literal["none", "optional", "required"]] = "none"
    required_outputs: ClassVar[frozenset[str]] = frozenset()
    external_outputs: ClassVar[frozenset[str]] = frozenset()
    _artifacts: ClassVar[Mapping[str, str]] = {}
    _metadata_fields: ClassVar[Mapping[str, Metadata[Any]]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        artifacts: dict[str, str] = {}
        external: set[str] = set()
        fields: dict[str, Metadata[Any]] = {}
        members = (vars(base).items() for base in reversed(cls.__mro__))
        for name, value in chain.from_iterable(members):
            if isinstance(value, Artifact):
                value._check_declaration(name, artifacts.get(name))
                artifacts[name] = value.role
                if value.external:
                    external.add(value.role)
            elif isinstance(value, Metadata):
                value._check_declaration(fields.get(name))
                fields[name] = value
        cls._artifacts = artifacts
        cls._metadata_fields = fields
        cls.required_outputs = frozenset(artifacts.values()).union(
            *(vars(base).get("required_outputs", ()) for base in cls.__mro__)
        )
        cls.external_outputs = frozenset(external).union(
            *(vars(base).get("external_outputs", ()) for base in cls.__mro__)
        )
        if len(set(artifacts.values())) != len(artifacts) or fields.keys() & artifacts.keys():
            raise InvalidPackage(f"Conflicting package fields on {cls.__name__}")

    @classmethod
    def create(cls, **values: object) -> StageResult:
        """Prepare a result from declared Python fields and validate it before publication."""
        from .runtime import StageResult

        unknown = values.keys() - cls._artifacts.keys() - cls._metadata_fields.keys()
        if unknown:
            raise InvalidPackage(f"Unknown fields on {cls.__name__}: {sorted(unknown)}")
        outputs: dict[str, Path] = {}
        for name, role in cls._artifacts.items():
            value = values.get(name)
            if not isinstance(value, Path):
                raise InvalidPackage(f"Artifact {name!r} requires a Path")
            outputs[role] = value
        metadata = {
            name: field._serialize(values, cls.__name__)
            for name, field in cls._metadata_fields.items()
        }
        return StageResult(outputs, metadata, _package=cls)

    @classmethod
    def _validate_metadata(cls, stage: str, metadata: JSON) -> None:
        for field in cls._metadata_fields.values():
            field.read(metadata, stage)

    @property
    def primary_ref(self) -> Ref:
        primary = self._record.primary_ref
        if primary is None:
            raise InvalidPackage(f"{self.ref} is missing the primary reference")
        return primary

    def __init__(self, record: Record) -> None:
        self.check_schema(record)
        if self._source_policy == "required" and not record.has_source:
            raise InvalidPackage(f"Missing Git sources for {record.ref}")
        self._record = record
        self.stage = record.stage
        self._roles: Mapping[str, object] | None = None
        if self._artifacts and isinstance(record.payload, Mapping) and "outputs" in record.payload:
            roles = record.payload["outputs"]
            if not isinstance(roles, Mapping):
                raise InvalidPackage(f"{record.ref} has invalid output metadata")
            self._roles = roles
        self.published_schema_version = record.schema_version

    @classmethod
    def check_schema(cls, record: Record) -> None:
        """Accept any minor within the declared major, without fetching artifacts."""
        from .._internal.packages.metadata import result_schema

        published = result_schema(record.schema_version, record.ref)
        expected = result_schema(getattr(cls, "schema_version", None), cls.__name__)
        major = expected.partition(".")[0]
        if published.partition(".")[0] != major:
            raise InvalidPackage(
                f"Incompatible result schema for {record.ref} (stage {record.stage or 'primary'}): "
                f"published {published}, {cls.__name__} supports {major}.x"
            )

    @classmethod
    def _validate_outputs(
        cls, stage: str, outputs: Mapping[str, Path], *, external: frozenset[str] = frozenset()
    ) -> None:
        """Apply the same artifact contract to local and published runs."""
        missing = cls.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(missing))
            raise InvalidPackage(f"Stage {stage!r} is missing outputs: {names}")
        for role, path in outputs.items():
            if role in cls.external_outputs or role in external:
                if not path.is_absolute():
                    raise InvalidPackage(f"External output {role!r} requires an absolute path")
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role!r} is not a regular file: {path}")

    @property
    def ref(self) -> Ref:
        return self._record.ref

    @property
    def payload(self) -> JSON:
        """Immutable flow-specific metadata, also available before fetching files."""
        return self._record.payload

    @property
    def files(self) -> Mapping[str, Path]:
        return self._record.files

    def _filename(self, name: str) -> str | None:
        if self._roles is None:
            return name
        value = self._roles.get(name)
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
