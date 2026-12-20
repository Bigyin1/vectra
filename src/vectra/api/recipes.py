"""Author a Conan package in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from .._internal.conan.types import class_requirements, requirement_list
from .._internal.packages.graph import Graph
from .._internal.publication import PackageInput
from .._internal.publication.hooks import ConanHooks
from .errors import InvalidPackage
from .records import JSON, Ref

if TYPE_CHECKING:
    from .catalog import Catalog
    from .runtime import Stage, StageResult


__all__ = ["PackageRecipe"]


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    external_names: ClassVar[frozenset[str]] = frozenset()
    upstream: ClassVar[str | tuple[str, ...]] = ()
    _upstream_names: ClassVar[tuple[str, ...]] = ()
    dev_requires: ClassVar[tuple[str, ...]] = ()
    stage: ClassVar[Stage | None] = None
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        from .runtime import Stage

        if cls.stage is not None and not isinstance(cls.stage, Stage):
            raise InvalidPackage("Declare a Stage object on the recipe")
        if "schema_version" in vars(cls):
            raise InvalidPackage("Declare schema_version on the result package only")
        cls._upstream_names = tuple(Ref(ref).package_name for ref in requirement_list(cls.upstream))
        if cls._upstream_names:
            cls._check_upstream()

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

    def _publication_input(self, result: StageResult | None = None) -> PackageInput:
        """Collect declared or generated files without executing a transformation."""
        reader = self.stage.result if self.stage else None
        sources = self.track_sources or (reader is not None and reader._source_policy == "required")
        files = self._declared_files() if result is None else dict(result.outputs)
        external = self.external_names if result is None else result.external_outputs
        if reader is not None:
            external |= reader._external_roles.intersection(files)
        return PackageInput(
            self._package_ref,
            self._package_payload(result.metadata if result and result.metadata else None),
            source=Path(self.recipe_folder) if sources else None,
            stage=self.stage.name if self.stage else None,
            schema_version=reader.schema_version if reader else None,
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
