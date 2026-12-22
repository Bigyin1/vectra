"""Author a Conan package in conanfile.py."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar, get_args

from frozendict import frozendict

from .._internal.conan.compat import matches_option_pattern
from .._internal.conan.types import InputScope
from .._internal.packages.graph import Graph
from .._internal.packages.metadata import InterfaceData, package_tags
from .._internal.publication import PackageInput
from .._internal.publication.hooks import ConanHooks
from .errors import InvalidPackage
from .package import Interface, _ResultLayout
from .records import JSON, Ref
from .runtime import Context, Package, Result

if TYPE_CHECKING:
    from .catalog import Catalog


__all__ = ["Input", "PackageRecipe", "Transformation"]

C = TypeVar("C", bound=Context)


@dataclass(frozen=True)
class Transformation(Generic[C]):
    """Pair a specialized tool with the context its callable accepts."""

    context_type: type[C]
    run: Callable[[C, Path], Result]

    def __post_init__(self) -> None:
        _check_context_type(self.context_type, "Transformation")
        if not callable(self.run):
            raise InvalidPackage("Transformation requires a callable tool")

    def __call__(self, ctx: Context, directory: Path) -> Result:
        if not isinstance(ctx, self.context_type):
            raise InvalidPackage(f"Expected {self.context_type.__name__}, got {type(ctx).__name__}")
        return self.run(ctx, directory)


def _check_context_type(value: type[Context], owner: str) -> None:
    if not isinstance(value, type) or not issubclass(value, Context):
        raise InvalidPackage(f"{owner} requires a Context subclass as context_type")


@dataclass(frozen=True)
class Input:
    """One direct host package, its expected reader and when it is needed.

    Build inputs carry their published pins only with inherit_pins=True.
    Set pin=True to also fix this input's identity for later stages.
    """

    ref: str
    result: type[Package]
    scope: InputScope
    group: str | None = field(default=None, kw_only=True)
    inherit_pins: bool = field(default=False, kw_only=True)
    pin: bool = field(default=False, kw_only=True)
    options: Mapping[str, str | int | bool] = field(default_factory=frozendict, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "options", self._checked_options())
        if self.group is not None and (
            not isinstance(self.group, str) or not self.group or self.group != self.group.strip()
        ):
            raise InvalidPackage(
                f"Expected a non-empty input group without surrounding whitespace for {self.ref}"
            )
        if not isinstance(self.inherit_pins, bool) or (self.inherit_pins and self.scope != "build"):
            raise InvalidPackage(f"inherit_pins requires a build input for {self.ref}")
        if not isinstance(self.pin, bool):
            raise InvalidPackage(f"pin must be a boolean for {self.ref}")
        if self.scope not in get_args(InputScope):
            raise InvalidPackage(f"Unknown input scope {self.scope!r} for {self.ref}")
        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"{self.ref} requires a Package subclass as result")

    def _active(self, *, root: bool, dev: bool) -> bool:
        """Runtime inputs follow every consumer. Only the working root builds or runs tools."""
        return self.scope == "runtime" or (root and (self.scope == "build" or dev))

    def _checked_options(self) -> Mapping[str, str | int | bool]:
        if not isinstance(self.options, Mapping):
            raise InvalidPackage(f"Expected a mapping of Conan options for {self.ref}")
        for key, value in self.options.items():
            if not isinstance(key, str) or not key or ":" in key or key.strip() != key:
                raise InvalidPackage(f"Expected an unscoped option name for {self.ref}: {key!r}")
            if type(value) not in (str, int, bool):
                raise InvalidPackage(f"Expected str, int or bool for {self.ref} option {key}")
        return frozendict(self.options)


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    # A flow with its own resolve_inputs() chooses the declaration format.
    inputs: ClassVar[object] = ()
    external_names: ClassVar[frozenset[str]] = frozenset()
    result: ClassVar[type[Package] | tuple[type[Interface], ...]] = Package
    _layout: ClassVar[_ResultLayout] = _ResultLayout(Package)
    context_type: ClassVar[type[Context]] = Context
    transform: Callable[[Context, Path], Result] | None = None
    artifacts: ClassVar[Mapping[str, str]] = {}
    artifact_roles: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False
    tags: ClassVar[tuple[str, ...]] = ()

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        cls.tags = package_tags(cls.tags)
        cls._check_contract()
        cls.validate_result_type()
        if removed := {"upstream", "dev_requires"} & vars(cls).keys():
            raise InvalidPackage(
                f"Replace {', '.join(sorted(removed))} with scoped inputs in resolve_inputs()"
            )
        cls._inputs = cls._index_inputs()
        if {"schema_id", "schema_version"} & vars(cls).keys():
            raise InvalidPackage("Declare interfaces on the result package only")

    @classmethod
    def result_interfaces(cls) -> tuple[type[Interface], ...]:
        """Interfaces declared by this recipe, including a single result."""
        return tuple(cls._layout._contracts.values())

    @classmethod
    def validate_result_type(cls) -> None:
        """Check extension-specific result requirements after core validation."""

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        """Expand the flow's declarations into ordered, typed Conan requirements."""
        if not isinstance(cls.inputs, (tuple, list)):
            raise InvalidPackage(
                f"{cls.__name__}.inputs must be a tuple or list. For one input use (item,)"
            )
        return tuple(cls.inputs)

    @classmethod
    def _checked_inputs(cls) -> Iterator[Input]:
        resolved = cls.resolve_inputs()
        if not isinstance(resolved, Iterable) or isinstance(resolved, (str, bytes, Mapping, Set)):
            raise InvalidPackage(
                f"{cls.__name__}.resolve_inputs() must return ordered Input values"
            )
        for index, item in enumerate(resolved):
            if not isinstance(item, Input):
                raise InvalidPackage(
                    f"{cls.__name__} input [{index}] expected Input, got {type(item).__name__}"
                )
            if not isinstance(item.ref, str):
                raise InvalidPackage(f"{cls.__name__} input [{index}] expected a string reference")
            yield item

    @classmethod
    def _index_inputs(cls) -> Mapping[str, Input]:
        inputs: dict[str, Input] = {}
        for item in cls._checked_inputs():
            name = Ref(item.ref).package_name
            if name == cls.name:
                raise InvalidPackage(f"Package {name!r} cannot depend on itself ({item.ref})")
            if name in inputs:
                raise InvalidPackage(f"Declare input package {name!r} only once")
            if item.options and any(
                matches_option_pattern(item.ref, key) for key in (cls.default_options or {})
            ):
                raise InvalidPackage(f"Use either Input.options or default_options for {item.ref}")
            inputs[name] = item
        if inputs and cls.requires:
            raise InvalidPackage("Use typed inputs or Conan requires separately")
        return inputs

    @classmethod
    def _check_contract(cls) -> None:
        if "context" in vars(cls):
            raise InvalidPackage("Conan reserves context. Use context_type for a Vectra context")
        cls._layout = _ResultLayout(cls.result)
        cls._check_transform()

    @classmethod
    def _check_transform(cls) -> None:
        _check_context_type(cls.context_type, cls.__name__)
        tool = cls.transform
        if tool is not None and not callable(tool):
            raise InvalidPackage(f"{cls.__name__} requires a callable transform")
        if not isinstance(tool, Transformation):
            return
        required = tool.context_type
        if issubclass(cls.context_type, required):
            return
        if "context_type" in vars(cls) or not issubclass(required, cls.context_type):
            raise InvalidPackage(
                f"{cls.__name__} transformation requires {required.__name__}, "
                f"got {cls.context_type.__name__}"
            )
        cls.context_type = required

    @property
    def package_ref(self) -> Ref:
        """Identify the working recipe before it has a published revision."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref.from_fields(self.name, self.version)

    def _package_payload(self, payload: JSON = None) -> JSON:
        return self.payload if payload is None else payload

    def declared_files(self) -> dict[str, Path]:
        """Resolve declared artifact paths relative to this recipe directory."""
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self.artifact_paths().items()}

    def context_options(self) -> Mapping[str, object]:
        """Project recipe settings into fields of the flow's context."""
        return {}

    def interface_metadata(
        self,
        interface_id: str,  # noqa: ARG002 - extension hook
        metadata: Mapping[str, JSON],
    ) -> Mapping[str, JSON]:
        """Customize one interface's metadata for editable and published packages."""
        return metadata

    def _interface_data(
        self, files: Mapping[str, Path], payload: JSON, aliases: Mapping[str, str]
    ) -> dict[str, InterfaceData]:
        payloads = self._layout.interface_payloads(payload)
        result = {}
        for name, contract in self._layout._contracts.items():
            data = self.interface_metadata(contract.id, payloads[name])
            roles = self._layout._role_keys[name]
            artifacts = {
                role: filename
                for role, key in roles.items()
                if (filename := aliases.get(key, key)) in files
            }
            result[contract.id] = InterfaceData(
                version=contract.version,
                artifacts=artifacts,
                metadata=json.loads(json.dumps(data, allow_nan=False)),
                metadata_schema=contract._json_schema(),
            )
        return result

    def _publication_input(self, result: Result | None = None) -> PackageInput:
        """Collect declared or generated files without executing a transformation."""
        reader = self._layout
        sources = self.track_sources or reader.requires_source
        files = self.declared_files() if result is None else dict(result.outputs)
        external = self.external_names if result is None else result.external_outputs
        aliases = self.artifact_roles if result is None else {}
        if aliases:
            reader._check_aliases(self.package_ref, aliases, files)
        external |= frozenset(aliases.get(key, key) for key in reader._external_roles).intersection(
            files
        )
        payload = self._package_payload(result.metadata if result and result.metadata else None)
        return PackageInput(
            self.package_ref,
            payload,
            source=Path(self.recipe_folder) if sources else None,
            tags=self.tags,
            roles={
                contract.id: tuple(reader._role_keys[name])
                for name, contract in reader._contracts.items()
            },
            interfaces=self._interface_data(files, payload, aliases),
            files=files,
            external_names=external,
        )

    @classmethod
    def _check_export_hooks(cls) -> None:
        """A standalone recipe cannot carry executable hooks from its producer."""
        for hook in (
            "config_options",
            "configure",
            "package_id",
            "package_info",
            "requirements",
            "package",
            "export",
            "source",
            "validate",
        ):
            if getattr(cls, hook, None) is not getattr(PackageRecipe, hook, None):
                raise InvalidPackage(f"Cannot export custom {hook}() in a standalone Conan recipe")

    @classmethod
    def _export_attributes(cls) -> dict[str, object]:
        """Keep Conan's declarative binary configuration without importing the flow."""
        return {
            key: value
            for key in ("options", "default_options", "package_type")
            if (value := getattr(cls, key, None)) is not None
        }

    def artifact_paths(self) -> Mapping[str, str]:
        """Map published file names to absolute or recipe-relative source paths."""
        return self.artifacts

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def prepare_publication_files(
        self, files: dict[str, Path], external_names: frozenset[str]
    ) -> None:
        """Allow extensions to check and supplement the final set of files before export."""

    def _resolve(self, catalog: Catalog, *, dev: bool = False) -> Graph:
        return Graph(
            catalog,
            self.package_ref,
            lockfile=self.lockfile,
            dev=dev,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )
