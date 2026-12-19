"""Typed access to a package in a resolved component graph."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar, Literal

from .errors import InvalidPackage

if TYPE_CHECKING:
    from pathlib import Path

    from .records import JSON, Record, Ref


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
    required_metadata: ClassVar[Mapping[str, type]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        fields: dict[str, type] = {}
        for base in (*cls.__bases__, cls):
            if not issubclass(base, Package):
                continue
            cls.required_outputs |= base.required_outputs
            cls.external_outputs |= base.external_outputs
            for name, kind in base.required_metadata.items():
                if name == "outputs" or fields.setdefault(name, kind) is not kind:
                    raise InvalidPackage(f"Invalid metadata declaration for {name!r}")
        cls.required_metadata = fields

    @classmethod
    def _validate_metadata(cls, stage: str, metadata: JSON) -> None:
        for name, kind in cls.required_metadata.items():
            if not isinstance(metadata, Mapping) or name not in metadata:
                raise InvalidPackage(f"Stage {stage!r} is missing metadata {name!r}")
            if type(metadata[name]) is not kind:
                raise InvalidPackage(f"Stage {stage!r} metadata {name!r} requires {kind.__name__}")

    def _check_contract(self, contract: type) -> None:
        if (
            contract is not type(self)
            and issubclass(contract, Package)
            and hasattr(contract, "schema_version")
        ):
            contract.check_schema(self._record)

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

    def file(self, name: str) -> Path:
        """Read a required artifact by its published filename."""
        if name not in self.files:
            raise InvalidPackage(f"Package {self.ref} does not provide {name}")
        return self.files[name]
