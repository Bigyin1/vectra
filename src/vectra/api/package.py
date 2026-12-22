"""Typed access to a package in a resolved Conan graph."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, TypeVar

from .errors import InvalidPackage
from .fields import Artifact, Metadata

if TYPE_CHECKING:
    from pydantic import BaseModel, JsonValue

    from .._internal.packages.history import Pin
    from .._internal.packages.metadata import InterfaceData
    from .records import JSON, Record, Ref

    _MetadataField = Metadata[str | int | bool | float | BaseModel]


@dataclass(frozen=True)
class Result:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    external_outputs: frozenset[str] = field(default=frozenset(), kw_only=True)
    _origin: object | None = field(default=None, repr=False, compare=False, kw_only=True)
    _interfaces: tuple[type[Interface], ...] = field(default=(), repr=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.external_outputs - self.outputs.keys():
            raise InvalidPackage("External outputs must be declared in the result")
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Outputs require non-empty string roles")

    @classmethod
    def combine(cls, *parts: Result) -> Result:
        """Combine independently produced interfaces, qualifying overlapping roles by ID."""
        if any(len(part._interfaces) != 1 or part._origin is not None for part in parts):
            raise InvalidPackage(
                "Combine two or more individual interface results before execution"
            )
        contracts = tuple(part._interfaces[0] for part in parts)
        layout = _ResultLayout(contracts)
        outputs: dict[str, Path] = {}
        metadata: dict[str, JSON] = {}
        for contract, part in zip(contracts, parts, strict=True):
            keys = layout._role_keys[contract.id]
            outputs.update((keys[role], path) for role, path in part.outputs.items())
            metadata[contract.id] = part.metadata
        return cls(
            outputs, metadata, external_outputs=layout._external_roles, _interfaces=contracts
        )


class GitSources:
    """Expose the Git checkout as a named result field."""

    def __init__(self, *, optional: bool = False) -> None:
        self.optional = optional

    def __get__(self, instance: Package | None, owner: type[Package]) -> Path | None:
        if instance is None:
            return None
        path = instance._access.source()
        if path is None and not self.optional:
            raise InvalidPackage(
                f"Fetch {instance.ref} using with_sources=True to read Git sources"
            )
        if path is not None and instance.is_editable:
            for directory in (path, *path.parents):
                if (directory / ".git").exists():
                    return directory
        return path


ContractT = TypeVar("ContractT", bound="Package")


@dataclass
class _Access:
    """One lazy materialization shared by every interface of a package."""

    record: Record
    load: Callable[[], Record] | None = None
    load_source: Callable[[], Record] | None = None

    def source(self) -> Path | None:
        if self.record.source is None and self.load_source is not None:
            self.load = self.load_source
            self.load_source = None
        return self.contents().source

    def contents(self) -> Record:
        if self.load is not None:
            self.record = self.load()
            self.load = None
        return self.record


def _contracts(readers: tuple[type[Interface], ...]) -> dict[str, type[Interface]]:
    contracts = {}
    for reader in readers:
        if not isinstance(reader, type) or not issubclass(reader, Interface):
            raise InvalidPackage("Expected an Interface subclass")
        key, _ = reader._identity()
        if key in contracts:
            raise InvalidPackage(f"Duplicate interface {key}")
        contracts[key] = reader
    return contracts


@dataclass
class _Fields:
    """Collect and validate each descriptor once, in inheritance order."""

    artifacts: dict[str, Artifact] = field(default_factory=dict)
    metadata: dict[str, _MetadataField] = field(default_factory=dict)
    sources: dict[str, GitSources] = field(default_factory=dict)

    @classmethod
    def collect(cls, owner: type[Package]) -> _Fields:
        fields = cls()
        members = (vars(base).items() for base in reversed(owner.__mro__))
        for name, value in chain.from_iterable(members):
            inherited = (
                fields.artifacts.get(name) or fields.metadata.get(name) or fields.sources.get(name)
            )
            if inherited is not None and type(value) is not type(inherited):
                raise InvalidPackage(f"Cannot shadow inherited field {owner.__name__}.{name}")
            if isinstance(value, (Artifact, Metadata, GitSources)):
                fields._add(owner, name, value)
        return fields

    def _add(
        self,
        owner: type[Package],
        name: str,
        value: Artifact | _MetadataField | GitSources,
    ) -> None:
        if name.startswith("_") or name in {"id", "version"} or hasattr(Interface, name):
            raise InvalidPackage(f"Reserved package field {owner.__name__}.{name}")
        if isinstance(value, Artifact):
            value._check_declaration(name, self.artifacts.get(name))
            self.artifacts[name] = value
        elif isinstance(value, Metadata):
            value._check_declaration(name, self.metadata.get(name))
            self.metadata[name] = value
        else:
            self.sources[name] = value


class Package:
    """Access one Conan selection, with or without published interfaces."""

    _contracts: ClassVar[Mapping[str, type[Interface]]] = {}
    _source_policy: ClassVar[Literal["none", "optional", "required"]] = "none"
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = ()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if {"schema_id", "schema_version"} & vars(cls).keys():
            raise InvalidPackage("Declare id and version on an Interface")
        if {"required_outputs", "external_outputs"} & vars(cls).keys():
            raise InvalidPackage("Declare files with Artifact() or Artifact(external=True)")
        if "requires" in vars(cls):
            raise InvalidPackage("Use requires_interfaces for package readers")
        cls._declare_fields()

    @classmethod
    def _declare_fields(cls) -> None:
        fields = _Fields.collect(cls)
        if (
            fields.artifacts
            or fields.metadata
            or fields.sources
            or any(hasattr(cls, key) for key in ("id", "version", "optional_roles"))
        ):
            raise InvalidPackage(f"Composite {cls.__name__}: Declare fields on an Interface")
        inherited = tuple(
            contract
            for base in cls.__bases__
            if issubclass(base, Package)
            for contract in base._contracts.values()
        )
        cls._contracts = _contracts((*inherited, *vars(cls).get("requires_interfaces", ())))
        cls.requires_interfaces = tuple(cls._contracts.values())
        if any(reader._source_policy == "required" for reader in cls.requires_interfaces):
            cls._source_policy = "required"

    @classmethod
    def check_interface(cls, record: Record) -> None:
        """Check all requested contracts without materializing package files."""
        cls._check_input(record)

    def __init__(self, record: Record) -> None:
        self._check_input(record)
        self._access = _Access(record)

    @property
    def _record(self) -> Record:
        return self._access.record

    @classmethod
    def _ids(cls) -> frozenset[str]:
        return frozenset(reader._identity()[0] for reader in cls._contracts.values())

    @classmethod
    def interface_type(cls, interface_id: str) -> type[Interface] | None:
        """Find the consumer's declaration for an ID, including composite readers."""
        for contract in cls._contracts.values():
            if contract._identity()[0] == interface_id:
                return contract
        return None

    @classmethod
    def _matches(cls, record: Record | Pin) -> bool:
        return cls._ids().issubset(record.interfaces)

    @classmethod
    def _check_input(cls, record: Record) -> None:
        for reader in cls._contracts.values():
            reader._check_version(record)
        if cls._source_policy == "required" and not record.has_source:
            raise InvalidPackage(f"Missing Git sources for {record.ref}")

    @property
    def interfaces(self) -> Mapping[str, InterfaceData]:
        """Published IDs, including interfaces unknown to this consumer."""
        return self._record.interfaces

    @property
    def tags(self) -> frozenset[str]:
        """Classifications published by the producer, independent of edge groups."""
        return self._record.tags

    def has_interface(self, reader: type[Package]) -> bool:
        """Test presence without checking compatibility or loading files."""
        return reader._matches(self._record)

    def interface(self, reader: type[ContractT]) -> ContractT:
        """Bind a consumer-owned interface to this selection."""
        value = reader(self._record)
        value._access = self._access
        return value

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

    @property
    def uses_sources(self) -> bool:
        """Whether the bound reader declares a Git source field for this package."""
        return self.has_source and self._source_policy != "none"

    def _contents(self) -> Record:
        return self._access.contents()

    @property
    def files(self) -> Mapping[str, Path]:
        return self._contents().files

    def _filename(self, name: str) -> str | None:
        matches = {
            data.artifacts[name]
            for data in self._record.interfaces.values()
            if name in data.artifacts
        }
        if len(matches) > 1:
            raise InvalidPackage(f"Ambiguous artifact role {name!r} in {self.ref}")
        return next(iter(matches), name)

    def has_output(self, name: str) -> bool:
        """Check the artifact using metadata without fetching any files."""
        return self._filename(name) in self._record.file_names

    def file(self, name: str) -> Path:
        """Read a declared artifact role or a published filename."""
        filename = self._filename(name)
        if filename is None or filename not in self.files:
            raise InvalidPackage(f"Package {self.ref} does not provide {name}")
        return self.files[filename]


class Interface(Package):
    """One versioned data contract, usable alone or bound to a Package."""

    optional_roles: ClassVar[tuple[str, ...]] = ()
    id: ClassVar[str]
    version: ClassVar[str]
    _fields: ClassVar[_Fields]

    @classmethod
    def _identity(cls) -> tuple[str, str]:
        from .._internal.packages.metadata import interface_id, interface_version

        return (
            interface_id(vars(cls).get("id"), cls.__name__),
            interface_version(getattr(cls, "version", None), cls.__name__),
        )

    @classmethod
    def accepts_version(cls, version: str) -> bool:
        """Override in the consumer to read other versions."""
        return version.partition(".")[0] == cls.version.partition(".")[0]

    @classmethod
    def _check_version(cls, record: Record) -> None:
        key, expected = cls._identity()
        data = record.interfaces.get(key)
        if data is None:
            raise InvalidPackage(
                f"Missing interface {key} for {record.ref}, found {sorted(record.interfaces)}"
            )
        if not cls.accepts_version(data.version):
            raise InvalidPackage(
                f"Incompatible interface {key} for {record.ref}: published {data.version}, "
                f"{cls.__name__} expects {expected}"
            )

        cls._validate_metadata(data.payload, str(record.ref))

    @classmethod
    def _validate_metadata(cls, metadata: Mapping[str, JSON], owner: str) -> None:
        try:
            cls.validate_metadata(metadata)
        except InvalidPackage as error:
            raise InvalidPackage(f"{owner} ({cls.id}): {error}") from error

    @classmethod
    def validate_metadata(cls, metadata: Mapping[str, JSON]) -> None:
        """Check domain invariants shared by all compatible versions, without file access."""

    @property
    def published_version(self) -> str:
        return self.interfaces[self.id].version

    @property
    def payload(self) -> JSON:
        return self.interfaces[self.id].payload

    def _filename(self, name: str) -> str | None:
        roles = self.interfaces[self.id].artifacts
        return roles.get(name, None if self._fields.artifacts or self.optional_roles else name)

    @classmethod
    def _json_schema(cls) -> dict[str, JsonValue]:
        from pydantic import create_model

        if not cls._fields.metadata:
            return {}
        # Pydantic accepts dynamic field definitions alongside reserved keyword arguments.
        fields: dict[str, Any] = {
            key: (item.kind, ...) for key, item in cls._fields.metadata.items()
        }
        schema: type[BaseModel] = create_model(cls.__name__, **fields)
        return schema.model_json_schema(mode="serialization")

    @classmethod
    def _declare_fields(cls) -> None:
        if cls.requires_interfaces:
            raise InvalidPackage("Declare interface requirements on a Package subclass")
        cls._contracts = {"": cls}
        cls._fields = _Fields.collect(cls)
        sources = cls._fields.sources.values()
        if sources:
            cls._source_policy = (
                "optional" if all(item.optional for item in sources) else "required"
            )

    @classmethod
    def create(cls, **values: object) -> Result:
        """Validate one interface's fields and create a transformation result."""
        unknown = values.keys() - cls._fields.artifacts.keys() - cls._fields.metadata.keys()
        if unknown:
            raise InvalidPackage(f"Unknown fields on {cls.__name__}: {sorted(unknown)}")
        outputs: dict[str, Path] = {}
        for name, artifact in cls._fields.artifacts.items():
            value = values.get(name)
            if not isinstance(value, Path):
                raise InvalidPackage(f"Artifact {name!r} requires a Path")
            outputs[artifact.role] = value
        metadata = {
            name: field._serialize(values, cls.__name__)
            for name, field in cls._fields.metadata.items()
        }
        return Result(
            outputs,
            metadata,
            external_outputs=frozenset(
                a.role for a in cls._fields.artifacts.values() if a.external
            ),
            _interfaces=(cls,),
        )


def _payload(value: JSON, name: str) -> Mapping[str, JSON]:
    if not isinstance(value, Mapping):
        raise InvalidPackage(f"Expected metadata for {name}")
    return value


class _ResultLayout:
    """Map interface-local roles into the flat file list used by Conan."""

    def __init__(self, declaration: type[Package] | tuple[type[Interface], ...]) -> None:
        self.declaration = declaration
        if isinstance(declaration, tuple):
            self.reader = Package
            if not declaration or len(declaration) == 1:
                raise InvalidPackage(
                    "Declare a single interface directly or a tuple of at least two"
                )
            self._contracts: Mapping[str, type[Interface]] = _contracts(declaration)
        else:
            if not isinstance(declaration, type) or not issubclass(declaration, Package):
                raise InvalidPackage("Result requires a Package subclass or a tuple of interfaces")
            self.reader = declaration
            declaration._ids()
            self._contracts = declaration._contracts
        self.name = ", ".join(item.__name__ for item in self._contracts.values()) or "Package"
        self.requires_source = any(
            item._source_policy == "required" for item in self._contracts.values()
        )
        self._declare_roles()

    def _declare_roles(self) -> None:
        """Qualify only repeated roles in the producer's flat Result namespace."""
        roles = {
            name: [
                *(field.role for field in reader._fields.artifacts.values()),
                *reader.optional_roles,
            ]
            for name, reader in self._contracts.items()
        }
        counts = Counter(chain.from_iterable(roles.values()))
        keys = {
            name: {role: f"{name}.{role}" if counts[role] > 1 else role for role in group}
            for name, group in roles.items()
        }
        if len({key for group in keys.values() for key in group.values()}) != counts.total():
            raise InvalidPackage(f"Conflicting package fields on {self.name}")
        self._role_keys = keys
        fields = {
            keys[name][field.role]: field
            for name, reader in self._contracts.items()
            for field in reader._fields.artifacts.values()
        }
        self._required_roles = frozenset(fields)
        self._external_roles = frozenset(key for key, field in fields.items() if field.external)

    def _check_aliases(
        self, owner: Ref, aliases: Mapping[str, str], files: Mapping[str, Path]
    ) -> None:
        """Check exact role names, including qualified roles shared across interfaces."""
        known = {key for group in self._role_keys.values() for key in group.values()}
        for role, filename in aliases.items():
            if role not in known:
                raise InvalidPackage(
                    f"{owner}: unknown artifact role {role!r}. Expected one of {sorted(known)}"
                )
            if filename not in files:
                raise InvalidPackage(
                    f"{owner}: artifact role {role!r} refers to undeclared file {filename!r}"
                )

    def interface_payloads(self, values: JSON) -> dict[str, Mapping[str, JSON]]:
        """Normalize single and composite payloads for both creation and publication."""
        if not self._contracts:
            return {}
        if values is None:
            values = {}
        payload = _payload(values, self.name)
        if "" in self._contracts:
            return {"": payload}
        if unknown := payload.keys() - self._contracts.keys():
            raise InvalidPackage(
                f"Unknown interfaces on {self.name}: {sorted(unknown)}. "
                f"Expected: {sorted(self._contracts)}"
            )
        return {name: _payload(payload.get(name, {}), name) for name in self._contracts}

    def _validate_outputs(
        self, owner: str, outputs: Mapping[str, Path], metadata: JSON, external: frozenset[str]
    ) -> None:
        """Apply the same artifact contract to local and published runs."""
        payloads = self.interface_payloads(metadata)
        missing = self._required_roles - outputs.keys()
        if missing:
            names = ", ".join(sorted(missing))
            raise InvalidPackage(f"Package {owner} is missing outputs: {names}")
        self._validate_paths(outputs, external | self._external_roles)
        for name, contract in self._contracts.items():
            for item in contract._fields.metadata.values():
                item.read(payloads[name], owner)

    @staticmethod
    def _validate_paths(outputs: Mapping[str, Path], external: frozenset[str]) -> None:
        for role, path in outputs.items():
            if role in external and not path.is_absolute():
                raise InvalidPackage(f"External output {role!r} requires an absolute path")
            if role not in external and not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role!r} is not a regular file: {path}")
