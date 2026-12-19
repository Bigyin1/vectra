"""Author a resource, a primary component or a stage in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import check_history, pin_dependencies
from ..._internal.publication.hooks import ConanHooks
from ..._internal.publication.inputs import PackageInput
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, Record, Ref
from ..stages import StageLock, StagePins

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
        if not isinstance(self, ComponentRecipe):
            for key in ("stage_constraints", "dependency_finals"):
                if getattr(self, key, None):
                    raise InvalidPackage(f"Only a ComponentRecipe can declare {key}")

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
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if self.track_sources else None,
            files=self._declared_files(),
            external_names=self.external_names,
        )

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    def dependency_packages(self, catalog: Catalog) -> dict[Ref, Record]:
        """Resolve the locked graph and fetch artifacts only for direct inputs."""
        if not self._references:
            return {}
        return self._dependency_packages(self._resolve(catalog))

    def _dependency_packages(self, graph: Graph) -> dict[Ref, Record]:
        if self.upstream_refs:
            check_history(self.upstream_refs, graph)
        return {ref: graph.artifact(ref) for ref in self._references}

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def publish(  # noqa: PLR0913 - Separate named publication inputs.
        self,
        catalog: Catalog,
        *,
        files: Mapping[str, Path] | None = None,
        payload: JSON = None,
        external_names: frozenset[str] | None = None,
        dependencies: tuple[Ref, ...] | None = None,
        selected_stages: Mapping[str, StagePins] | None = None,
    ) -> Record:
        """Publish the declared files or the supplied outputs with their resolved inputs.

        Names in ``external_names`` point to files on shared storage. Pass the
        exact references used by the tool to check them against the lockfile.
        Packaged RTL retains its declared source manifest with supplied outputs.
        """
        record = self._publication_input(payload)
        record.selected_stages = selected_stages or {}
        if external_names is None:
            external_names = self.external_names if files is None else frozenset()
        self._set_publication_files(record, files, external_names)
        validate_release_lockfile(self.lockfile)
        graph = self._resolve(catalog) if self._references else None
        return self._publish(catalog, record, graph, dependencies)

    def _publish(
        self,
        catalog: Catalog,
        record: PackageInput,
        graph: Graph | None,
        dependencies: tuple[Ref, ...] | None,
    ) -> Record:
        from .component import ComponentRecipe

        if isinstance(self, ComponentRecipe):
            record.stage_lock = StageLock._load_if_present(self.stage_lockfile)
        record, requirements = pin_dependencies(
            record,
            graph,
            self._references,
            dependencies=dependencies,
        )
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
