"""Author a Conan package in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import pin_dependencies
from ..._internal.publication.hooks import ConanHooks
from ..._internal.publication.inputs import PackageInput as PackageInput
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, Record, Ref

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..runtime import Stage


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
        from ..runtime import Stage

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

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        sources = self.track_sources or (self.stage and self.stage._requires_sources)
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if sources else None,
            stage=self.stage.name if self.stage else None,
            schema_version=self.stage._schema_version() if self.stage else None,
            files=self._declared_files(),
            external_names=self.external_names,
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
        record = self._publication_input(payload)
        if external_names is None:
            external_names = self.external_names if files is None else frozenset()
        self._set_publication_files(record, files, external_names)
        validate_release_lockfile(self.lockfile)
        return self._publish(catalog, record)

    def _publish(
        self,
        catalog: Catalog,
        record: PackageInput,
        graph: Graph | None = None,
    ) -> Record:
        direct = self._references
        requirements = pin_dependencies(graph or self._resolve(catalog), direct) if direct else ()
        return publish(
            catalog,
            Path(self.recipe_folder) / "conanfile.py",
            record,
            dependencies=requirements,
            lockfile=self.lockfile,
        )

    def _set_publication_files(
        self,
        record: PackageInput,
        files: Mapping[str, Path] | None,
        external_names: frozenset[str],
    ) -> None:
        if files is not None:
            record.files = dict(files)
        record.external_names = external_names

    def _resolve(self, catalog: Catalog, *, dev: bool = False) -> Graph:
        return Graph(
            catalog,
            self._package_ref,
            lockfile=self.lockfile,
            dev=dev,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )
