"""Author a resource, a primary component or a stage in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import pin_dependencies, upstream_history
from ..._internal.publication.hooks import ConanHooks
from ..._internal.publication.inputs import PackageInput as PackageInput
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, Record, Ref

if TYPE_CHECKING:
    from ..catalog import Catalog


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    external_names: ClassVar[frozenset[str]] = frozenset()
    requires_packages: ClassVar[tuple[str, ...]] = ()
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False
    upstream_refs: Mapping[str, Ref] = {}

    def _prepare_recipe(self) -> None:
        from .component import ComponentRecipe
        from .stage import StageRecipe

        if not isinstance(self, StageRecipe) and getattr(self, "upstream", None):
            raise InvalidPackage("Only a StageRecipe can declare upstream")
        if not isinstance(self, ComponentRecipe) and getattr(self, "component_results", None):
            raise InvalidPackage("Only a ComponentRecipe can declare component_results")

    @property
    def _package_ref(self) -> Ref:
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref.from_fields(self.name, self.version)

    @property
    def _references(self) -> tuple[Ref, ...]:
        return (*self.upstream_refs.values(), *map(Ref, self.requires_packages))

    def _package_payload(self, payload: JSON = None) -> JSON:
        return self.payload if payload is None else payload

    def _declared_files(self) -> dict[str, Path]:
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        from .component import ComponentRecipe
        from .stage import StageRecipe

        include_git = self.track_sources
        if isinstance(self, StageRecipe):
            include_git |= self.definition._requires_sources
        elif isinstance(self, ComponentRecipe) and hasattr(self, "primary_stage"):
            include_git |= self.primary_stage._requires_sources
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if include_git else None,
            files=self._declared_files(),
            external_names=self.external_names,
        )

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    def dependency_packages(self, catalog: Catalog) -> dict[Ref, Record]:
        """Resolve the locked graph and fetch artifacts only for direct inputs."""
        if not self._references:
            return {}
        graph = self._resolve(catalog)
        if self.upstream_refs:
            upstream_history(self._publication_input(), graph)
        return self._dependency_packages(graph)

    def _dependency_packages(self, graph: Graph) -> dict[Ref, Record]:
        return {ref: graph.artifact(ref) for ref in self._references}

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
        """Publish a primary or standalone package using its locked inputs."""
        from .stage import StageRecipe

        if isinstance(self, StageRecipe):
            raise InvalidPackage("Publish stage outputs using StageContext.publish(result)")
        record = self._publication_input(payload)
        if external_names is None:
            external_names = self.external_names if files is None else frozenset()
        self._set_publication_files(record, files, external_names)
        validate_release_lockfile(self.lockfile)
        graph = self._publication_graph(catalog, record)
        return self._publish(catalog, record, graph, None)

    def _publication_graph(self, catalog: Catalog, _record: PackageInput) -> Graph | None:
        return self._resolve(catalog) if self._references else None

    def _publish(
        self,
        catalog: Catalog,
        record: PackageInput,
        graph: Graph | None,
        dependencies: tuple[Ref, ...] | None,
    ) -> Record:
        requirements = pin_dependencies(
            record,
            graph,
            self._references,
            dependencies=dependencies,
        )
        for pins in record.selected_stages.values():
            pins.require_binaries(catalog)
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

    def _resolve(self, catalog: Catalog) -> Graph:
        return Graph(
            catalog,
            self._package_ref,
            lockfile=self.lockfile,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )
