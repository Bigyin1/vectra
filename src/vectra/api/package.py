"""Typed access to a package in a resolved Conan graph."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, TypeVar, cast, overload

from typing_extensions import Self

from .errors import InvalidPackage
from .fields import Artifact, Metadata

if TYPE_CHECKING:
    from .._internal.packages.metadata import InterfaceData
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


ContractT = TypeVar("ContractT", bound="Interface")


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


class _Binding(Generic[ContractT]):
    def __init__(self, reader: type[ContractT]) -> None:
        self.reader = reader

    @overload
    def __get__(self, instance: None, owner: type[Package]) -> _Binding[ContractT]: ...
    @overload
    def __get__(self, instance: Package, owner: type[Package]) -> ContractT: ...
    def __get__(
        self, instance: Package | None, owner: type[Package]
    ) -> ContractT | _Binding[ContractT]:
        return self if instance is None else instance.interface(self.reader)


class Package:
    """Access one Conan selection, with or without published interfaces."""

    _contracts: ClassVar[Mapping[str, type[Interface]]] = {}
    _source_policy: ClassVar[Literal["none", "optional", "required"]] = "none"
    _external_roles: ClassVar[frozenset[str]] = frozenset()
    _role_keys: ClassVar[Mapping[str, Mapping[str, str]]] = {}
    _required_roles: ClassVar[frozenset[str]] = frozenset()
    _artifacts: ClassVar[Mapping[str, Artifact]] = {}

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        if {"schema_id", "schema_version"} & vars(cls).keys():
            raise InvalidPackage("Declare id and version on an Interface")
        cls._declare_fields()

    @classmethod
    def _declare_fields(cls) -> None:
        if any(
            isinstance(v, (Artifact, Metadata, GitSources, _Binding)) for v in vars(cls).values()
        ):
            raise InvalidPackage("Declare fields and bindings on an Interface")

    def __init__(self, record: Record) -> None:
        self._check_input(record)
        self._access = _Access(record)

    @property
    def _record(self) -> Record:
        return self._access.record

    @classmethod
    def _ids(cls) -> frozenset[str]:
        contracts = cls._contracts
        ids = frozenset(reader._identity()[0] for reader in contracts.values())
        if len(ids) != len(contracts):
            raise InvalidPackage(f"Duplicate interface on {cls.__name__}")
        return ids

    @classmethod
    def interface_type(cls, interface_id: str) -> type[Interface] | None:
        """Find the consumer's declaration for an ID, including bound interfaces."""
        for contract in cls._contracts.values():
            if contract._identity()[0] == interface_id:
                return contract
        return None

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

    def has_interface(self, reader: type[Interface]) -> bool:
        """Test presence without checking compatibility or loading files."""
        return reader._ids().issubset(self.interfaces)

    def interface(self, reader: type[ContractT]) -> ContractT:
        """Bind a consumer-owned interface to this selection."""
        value = reader(self._record)
        value._access = self._access
        return value

    @classmethod
    def _check_bindings(cls, values: object) -> None:
        if not cls._contracts or "" in cls._contracts or values is None:
            return
        if not isinstance(values, Mapping):
            raise InvalidPackage(f"Expected metadata for {cls.__name__}")
        if unknown := values.keys() - cls._contracts.keys():
            raise InvalidPackage(
                f"Unknown bindings on {cls.__name__}: {sorted(unknown)}. "
                f"Expected: {sorted(cls._contracts)}"
            )

    @classmethod
    def _validate_outputs(
        cls, owner: str, outputs: Mapping[str, Path], metadata: object, external: frozenset[str]
    ) -> None:
        """Apply the same artifact contract to local and published runs."""
        cls._check_bindings(metadata)
        missing = cls._required_roles - outputs.keys()
        if missing:
            names = ", ".join(sorted(missing))
            raise InvalidPackage(f"Package {owner} is missing outputs: {names}")
        cls._validate_paths(outputs, external | cls._external_roles)
        for name, contract in cls._contracts.items():
            data = metadata.get(name) if name and isinstance(metadata, Mapping) else metadata
            for item in contract._metadata_fields.values():
                item.read(data, owner)

    @staticmethod
    def _validate_paths(outputs: Mapping[str, Path], external: frozenset[str]) -> None:
        for role, path in outputs.items():
            if role in external and not path.is_absolute():
                raise InvalidPackage(f"External output {role!r} requires an absolute path")
            if role not in external and not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role!r} is not a regular file: {path}")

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
    """A versioned contract or a local composition of contracts on one package."""

    optional_roles: ClassVar[tuple[str, ...]] = ()
    id: ClassVar[str]
    version: ClassVar[str]
    _metadata_fields: ClassVar[Mapping[str, Metadata[Any]]] = {}

    @classmethod
    def _is_composite(cls) -> bool:
        return "" not in cls._contracts

    @classmethod
    def bind(cls) -> _Binding[Self]:
        """Require one versioned interface in a flat composition."""
        if cls._is_composite():
            raise InvalidPackage(f"Cannot bind {cls.__name__}: nested interfaces are unsupported")
        return _Binding(cls)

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
        if cls._is_composite():
            raise InvalidPackage("Check version compatibility on a bound interface")
        return version.partition(".")[0] == cls.version.partition(".")[0]

    @classmethod
    def check_interface(cls, record: Record) -> None:
        """Check all requested contracts without materializing package files."""
        cls._check_input(record)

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

    @property
    def published_version(self) -> str:
        if self._is_composite():
            raise InvalidPackage("Read published_version on a bound interface")
        return self.interfaces[self.id].version

    @property
    def payload(self) -> JSON:
        if self._is_composite():
            return super().payload
        return cast("JSON", self.interfaces[self.id].metadata)

    def _filename(self, name: str) -> str | None:
        if self._is_composite():
            return super()._filename(name)
        roles = self.interfaces[self.id].artifacts
        return roles.get(name, None if self._artifacts or self.optional_roles else name)

    @classmethod
    def _json_schema(cls) -> dict[str, Any]:
        from pydantic import create_model

        if not cls._metadata_fields:
            return {}
        fields: dict[str, Any] = {
            key: (item.kind, ...) for key, item in cls._metadata_fields.items()
        }
        return cast(
            dict[str, Any],
            create_model(cls.__name__, **fields).model_json_schema(mode="serialization"),
        )

    @classmethod
    def _declare_fields(cls) -> None:
        if {"required_outputs", "external_outputs"} & vars(cls).keys():
            raise InvalidPackage("Declare files with Artifact() or Artifact(external=True)")

        declarations = cls._declarations()
        bindings = {k: v.reader for k, v in declarations.items() if isinstance(v, _Binding)}
        if bindings:
            if (
                len(bindings) != len(declarations)
                or any(hasattr(cls, key) for key in ("id", "version"))
                or cls.optional_roles
            ):
                raise InvalidPackage(
                    f"Composite {cls.__name__} cannot declare fields, optional roles, id or version"
                )
            cls._contracts = bindings
            cls._ids()
            # Optional Git checkouts belong only to the interface that reads them.
            if any(reader._source_policy == "required" for reader in bindings.values()):
                cls._source_policy = "required"
        else:
            # A standalone contract keeps metadata at the root.
            cls._contracts = {"": cls}
            cls._artifacts = {k: v for k, v in declarations.items() if isinstance(v, Artifact)}
            cls._metadata_fields = {
                k: v for k, v in declarations.items() if isinstance(v, Metadata)
            }
        cls._declare_roles()

    @classmethod
    def _declare_roles(cls) -> None:
        """Qualify only repeated roles in the producer's flat Result namespace."""
        roles = {
            name: [*(field.role for field in reader._artifacts.values()), *reader.optional_roles]
            for name, reader in cls._contracts.items()
        }
        counts = Counter(chain.from_iterable(roles.values()))
        keys = {
            name: {role: f"{name}.{role}" if counts[role] > 1 else role for role in group}
            for name, group in roles.items()
        }
        if len({key for group in keys.values() for key in group.values()}) != counts.total():
            raise InvalidPackage(f"Conflicting package fields on {cls.__name__}")
        cls._role_keys = keys
        fields = {
            keys[name][field.role]: field
            for name, reader in cls._contracts.items()
            for field in reader._artifacts.values()
        }
        cls._required_roles = frozenset(fields)
        cls._external_roles = frozenset(key for key, field in fields.items() if field.external)

    @classmethod
    def _declarations(cls) -> dict[str, Any]:
        """Collect descriptors in inheritance order without invoking them."""
        fields: dict[str, Any] = {}
        members = (vars(base).items() for base in reversed(cls.__mro__))
        for name, value in chain.from_iterable(members):
            inherited = fields.get(name)
            if inherited is not None and type(value) is not type(inherited):
                raise InvalidPackage(f"Cannot shadow inherited field {cls.__name__}.{name}")
            if not isinstance(value, (Artifact, Metadata, GitSources, _Binding)):
                continue
            if name.startswith("_") or name in {"id", "version"} or hasattr(Interface, name):
                raise InvalidPackage(f"Reserved package field {cls.__name__}.{name}")
            if isinstance(value, (Artifact, Metadata)):
                value._check_declaration(name, inherited)
            fields[name] = value
        return fields

    @classmethod
    def create(cls, **values: object) -> Result:
        """Create a flat result, keeping metadata local to each binding."""
        if not cls._is_composite():
            return cls._create_fields(values)
        return cls._create_composite(values)

    @classmethod
    def _create_composite(cls, values: Mapping[str, object]) -> Result:
        cls._check_bindings(values)
        outputs: dict[str, Path] = {}
        metadata: dict[str, JSON] = {}
        for name, reader in cls._contracts.items():
            value = values.get(name, {})
            if not isinstance(value, Mapping):
                raise InvalidPackage(f"Expected fields for {name}")
            result = reader.create(**value)
            for role, path in result.outputs.items():
                outputs[cls._role_keys[name][role]] = path
            metadata[name] = result.metadata
        return Result(outputs, metadata, external_outputs=cls._external_roles, _package=cls)

    @classmethod
    def _create_fields(cls, values: Mapping[str, object]) -> Result:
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
