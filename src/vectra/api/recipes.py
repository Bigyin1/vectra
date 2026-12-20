"""Author a Conan package in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from .._internal.packages.graph import Graph
from .._internal.publication import PackageInput
from .._internal.publication.hooks import ConanHooks
from .errors import InvalidPackage
from .records import JSON, Record, Ref

if TYPE_CHECKING:
    from .catalog import Catalog
    from .runtime import Stage


__all__ = ["PackageRecipe"]


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    external_names: ClassVar[frozenset[str]] = frozenset()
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

    @property
    def _package_ref(self) -> Ref:
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref.from_fields(self.name, self.version)

    @property
    def _references(self) -> tuple[Ref, ...]:
        declared = getattr(type(self), "requires", None) or ()
        return (Ref(declared),) if isinstance(declared, str) else tuple(map(Ref, declared))

    def _package_payload(self, payload: JSON = None) -> JSON:
        return self.payload if payload is None else payload

    def _declared_files(self) -> dict[str, Path]:
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def _publication_input(
        self,
        payload: JSON = None,
        *,
        files: Mapping[str, Path] | None = None,
        external_names: frozenset[str] | None = None,
    ) -> PackageInput:
        sources = self.track_sources or (
            self.stage is not None and self.stage.result._source_policy == "required"
        )
        if external_names is None:
            external_names = self.external_names if files is None else frozenset()
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if sources else None,
            stage=self.stage.name if self.stage else None,
            schema_version=self.stage._schema_version() if self.stage else None,
            files=self._declared_files() if files is None else dict(files),
            external_names=external_names,
        )

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def publish(
        self,
        catalog: Catalog,
        *,
        files: Mapping[str, Path] | None = None,
        payload: JSON = None,
        external_names: frozenset[str] | None = None,
    ) -> Record:
        """Publish a standalone resource using its locked inputs."""
        if self.stage is not None:
            raise InvalidPackage(
                "Publish stages using StageContext.publish(result) or ctx.publish()"
            )
        context = catalog.context(self)
        record = self._publication_input(payload, files=files, external_names=external_names)
        return context._publish(record)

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
