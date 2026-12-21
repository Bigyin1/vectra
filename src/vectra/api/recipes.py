"""Author a Conan package in conanfile.py."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from .._internal.conan.types import InputScope
from .._internal.packages.graph import Graph
from .._internal.publication import PackageInput
from .._internal.publication.hooks import ConanHooks
from .errors import InvalidPackage
from .records import JSON, Ref
from .runtime import Context, Package, Result

if TYPE_CHECKING:
    from .catalog import Catalog


__all__ = ["Input", "PackageRecipe"]


@dataclass(frozen=True)
class Input:
    """One direct host package, its expected reader and when it is needed.

    Build inputs from the same component carry their published pins.
    Set pin=True to also fix this input's identity for later stages.
    """

    ref: str
    result: type[Package]
    scope: InputScope
    pin: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.pin, bool):
            raise InvalidPackage(f"pin must be a boolean for {self.ref}")
        if self.scope not in ("runtime", "build", "dev"):
            raise InvalidPackage(f"Unknown input scope {self.scope!r} for {self.ref}")
        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"{self.ref} requires a Package subclass as result")


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    _inputs: ClassVar[Mapping[str, Input]] = {}
    external_names: ClassVar[frozenset[str]] = frozenset()
    result: ClassVar[type[Package]] = Package
    context_type: ClassVar[type[Context]] = Context
    transform: Callable[[Any, Path], Result] | None = None
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        cls._check_contract()
        if removed := {"upstream", "dev_requires"} & vars(cls).keys():
            raise InvalidPackage(
                f"Replace {', '.join(sorted(removed))} with scoped inputs in resolve_inputs()"
            )
        cls._inputs = cls._index_inputs()
        if {"schema_id", "schema_version"} & vars(cls).keys():
            raise InvalidPackage("Declare schema_id and schema_version on the result package only")

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        """Expand the flow's declarations into ordered, typed Conan requirements."""
        return ()

    @classmethod
    def _index_inputs(cls) -> Mapping[str, Input]:
        inputs: dict[str, Input] = {}
        for item in cls.resolve_inputs():
            name = Ref(item.ref).package_name
            if name == cls.name:
                raise InvalidPackage(f"Package {name!r} cannot depend on itself ({item.ref})")
            if name in inputs:
                raise InvalidPackage(f"Declare input package {name!r} only once")
            inputs[name] = item
        if inputs and cls.requires:
            raise InvalidPackage("Use typed inputs or Conan requires separately")
        return inputs

    @classmethod
    def _check_contract(cls) -> None:
        if "context" in vars(cls):
            raise InvalidPackage("Conan reserves context. Use context_type for a Vectra context")
        if not isinstance(cls.result, type) or not issubclass(cls.result, Package):
            raise InvalidPackage(f"{cls.__name__} requires a Package subclass as result")
        if cls.result is not Package:
            cls.result._schema()
        if not isinstance(cls.context_type, type) or not issubclass(cls.context_type, Context):
            raise InvalidPackage(f"{cls.__name__} requires a Context subclass as context_type")
        if cls.transform is not None and not callable(cls.transform):
            raise InvalidPackage(f"{cls.__name__} requires a callable transform")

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
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def context_options(self) -> Mapping[str, object]:
        """Project recipe settings into fields of the flow's context."""
        return {}

    def _publication_input(self, result: Result | None = None) -> PackageInput:
        """Collect declared or generated files without executing a transformation."""
        reader = self.result
        sources = self.track_sources or reader._source_policy == "required"
        files = self.declared_files() if result is None else dict(result.outputs)
        external = self.external_names if result is None else result.external_outputs
        external |= reader._external_roles.intersection(files)
        return PackageInput(
            self.package_ref,
            self._package_payload(result.metadata if result and result.metadata else None),
            source=Path(self.recipe_folder) if sources else None,
            schema_id=getattr(reader, "schema_id", None),
            schema_version=getattr(reader, "schema_version", None),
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

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def _prepare_publication_files(
        self, files: dict[str, Path], external_names: frozenset[str]
    ) -> None:
        """Allow add-ons to check and supplement the final set of files before export."""

    def _resolve(self, catalog: Catalog, *, dev: bool = False) -> Graph:
        return Graph(
            catalog,
            self.package_ref,
            lockfile=self.lockfile,
            dev=dev,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )
