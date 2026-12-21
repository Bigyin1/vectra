"""Author a Conan package in conanfile.py."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from .._internal.conan.types import class_requirements, requirement_list
from .._internal.packages.graph import Graph
from .._internal.packages.metadata import result_schema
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
    """One direct host package, its expected reader and when it is needed."""

    ref: str
    result: type[Package]
    scope: Literal["runtime", "build", "dev"]

    def __post_init__(self) -> None:
        if self.scope not in ("runtime", "build", "dev"):
            raise InvalidPackage(f"Unknown input scope {self.scope!r} for {self.ref}")
        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"{self.ref} requires a Package subclass as result")


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    _inputs: ClassVar[tuple[Input, ...]] = ()
    external_names: ClassVar[frozenset[str]] = frozenset()
    upstream: ClassVar[str | tuple[str, ...]] = ()
    _upstream_names: ClassVar[tuple[str, ...]] = ()
    dev_requires: ClassVar[tuple[str, ...]] = ()
    result: ClassVar[type[Package]] = Package
    context_type: ClassVar[type[Context]] = Context
    transform: Callable[[Any, Path], Result] | None = None
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        cls._check_contract()
        cls._inputs = tuple(cls.resolve_inputs())
        if cls._inputs:
            cls._check_inputs()
        if "schema_version" in vars(cls):
            raise InvalidPackage("Declare schema_version on the result package only")
        cls._upstream_names = tuple(Ref(ref).package_name for ref in requirement_list(cls.upstream))
        if cls._upstream_names:
            cls._check_upstream()

    @classmethod
    def resolve_inputs(cls) -> Iterable[Input]:
        """Expand the flow's declarations into ordered, typed Conan requirements."""
        return ()

    @classmethod
    def _check_inputs(cls) -> None:
        if cls.requires or cls.upstream or cls.dev_requires:
            raise InvalidPackage("Use typed inputs or requires/upstream/dev_requires separately")
        names: set[str] = set()
        for item in cls._inputs:
            name = Ref(item.ref).package_name
            if name in names:
                raise InvalidPackage(f"Declare input package {name!r} only once")
            names.add(name)

    @classmethod
    def _check_contract(cls) -> None:
        if "context" in vars(cls):
            raise InvalidPackage("Conan reserves context. Use context_type for a Vectra context")
        if not isinstance(cls.result, type) or not issubclass(cls.result, Package):
            raise InvalidPackage(f"{cls.__name__} requires a Package subclass as result")
        if cls.result is not Package:
            result_schema(getattr(cls.result, "schema_version", None), cls.result.__name__)
        if not isinstance(cls.context_type, type) or not issubclass(cls.context_type, Context):
            raise InvalidPackage(f"{cls.__name__} requires a Context subclass as context_type")
        if cls.transform is not None and not callable(cls.transform):
            raise InvalidPackage(f"{cls.__name__} requires a callable transform")

    @classmethod
    def _check_upstream(cls) -> None:
        regular = requirement_list(getattr(cls, "requires", None))
        names = {Ref(ref).package_name for ref in (*regular, *cls.dev_requires)}
        for name in cls._upstream_names:
            if name in names:
                raise InvalidPackage(f"Declare upstream package {name!r} only once, in upstream")
            names.add(name)

    @property
    def _package_ref(self) -> Ref:
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref.from_fields(self.name, self.version)

    @property
    def _references(self) -> tuple[Ref, ...]:
        return tuple(map(Ref, class_requirements(type(self))))

    def _package_payload(self, payload: JSON = None) -> JSON:
        return self.payload if payload is None else payload

    def _declared_files(self) -> dict[str, Path]:
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def context_options(self) -> Mapping[str, object]:
        """Project recipe settings into fields of the flow's context."""
        return {}

    def _publication_input(self, result: Result | None = None) -> PackageInput:
        """Collect declared or generated files without executing a transformation."""
        reader = self.result
        sources = self.track_sources or reader._source_policy == "required"
        files = self._declared_files() if result is None else dict(result.outputs)
        external = self.external_names if result is None else result.external_outputs
        external |= reader._external_roles.intersection(files)
        return PackageInput(
            self._package_ref,
            self._package_payload(result.metadata if result and result.metadata else None),
            source=Path(self.recipe_folder) if sources else None,
            schema_version=getattr(reader, "schema_version", None),
            files=files,
            external_names=external,
        )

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
            self._package_ref,
            lockfile=self.lockfile,
            dev=dev,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )
