"""Author a resource, a primary component or a stage in conanfile.py."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.packages.graph import Graph
from ..._internal.publication.declarations import stage_references
from ..._internal.publication.dependencies import check_history, pin_dependencies
from ..._internal.publication.hooks import ConanHooks
from ..._internal.publication.inputs import PackageInput
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, ComponentKind, Record, Ref
from ..stages import StagePins, stage_key, validate_inputs

if TYPE_CHECKING:
    from ..catalog import Catalog
    from ..runtime import StagePackage


class PackageRecipe(ConanHooks):
    """Standalone resources and common operations for all Vectra recipes."""

    external_names: ClassVar[frozenset[str]] = frozenset()
    requires_packages: ClassVar[tuple[str, ...]] = ()
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False
    upstream_refs: Mapping[str, Ref] = {}

    def _prepare_recipe(self) -> None:
        if not isinstance(self, StageRecipe) and getattr(self, "upstream", None):
            raise InvalidPackage("Only a StageRecipe can declare upstream")
        if not isinstance(self, ComponentRecipe) and getattr(self, "stage_constraints", None):
            raise InvalidPackage("Only a ComponentRecipe can declare stage_constraints")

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
        refs = self._references
        if not refs:
            return {}
        graph = self._resolve(catalog)
        if self.upstream_refs:
            check_history(self.upstream_refs, graph)
        return {ref: graph.artifact(ref) for ref in refs}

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
        declared = self._references
        graph = self._resolve(catalog) if declared else None
        record, requirements = pin_dependencies(
            record,
            graph,
            declared,
            dependencies=dependencies,
            stage_lockfile=self.lockfile.with_name("vectra.lock"),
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


class ComponentRecipe(PackageRecipe):
    """Primary component that owns the optional lock of its dependencies' stages."""

    component_kind: ClassVar[ComponentKind | None] = None
    stage_constraints: ClassVar[Mapping[str, Mapping[str, str]]] = {}
    final_stage: ClassVar[str] = ""

    @classmethod
    def stage_recipes(cls) -> tuple[type[StageRecipe], ...]:
        """Return the recipe types available for this component, including side stages."""
        return ()

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        record.primary = True
        record.component_kind = self.component_kind
        record.stage_constraints = self.stage_constraints
        return record

    @property
    def stage_lockfile(self) -> Path:
        return Path(self.recipe_folder) / "vectra.lock"

    def stage_inputs(self, catalog: Catalog) -> dict[Ref, str]:
        """Primary dependencies and package IDs, without fetching artifacts."""
        graph = self._resolve(catalog)
        return {
            item.ref: graph.package_id(item.ref)
            for item in graph.records
            if item.is_primary and item.ref != graph.root_ref
        }


@dataclass(frozen=True)
class _Alternatives:
    recipes: tuple[type[ComponentRecipe | StageRecipe], ...]


def one_of(*recipes: type[ComponentRecipe | StageRecipe]) -> _Alternatives:
    """Require exactly one of these upstream recipes."""
    if not recipes or len(recipes) == 1:
        raise InvalidPackage("one_of requires at least two input recipes")
    return _Alternatives(recipes)


class StageRecipe(PackageRecipe):
    """A flow binds a stage key and naming rule. Projects supply input versions."""

    inputs: ClassVar[tuple[type[ComponentRecipe | StageRecipe] | _Alternatives, ...]] = ()
    result: ClassVar[type[StagePackage]]
    component: ClassVar[str] = ""
    stage: ClassVar[str] = ""
    primary_stage: ClassVar[str] = "primary"
    upstream: ClassVar[Mapping[str, str]] = {}

    @classmethod
    def input_types(cls) -> tuple[dict[str, type[ComponentRecipe | StageRecipe]], ...]:
        """Map each required input slot to its permitted recipe types."""
        groups = []
        seen: set[str] = set()
        for item in cls.inputs:
            choices = item.recipes if isinstance(item, _Alternatives) else (item,)
            group = {}
            for recipe in choices:
                name = stage_key(
                    recipe.stage if issubclass(recipe, StageRecipe) else cls.primary_stage
                )
                if not name or name in seen:
                    raise InvalidPackage(f"Duplicate or empty input {name!r} for {cls.stage}")
                seen.add(name)
                group[name] = recipe
            groups.append(group)
        return tuple(groups)

    @staticmethod
    def package_name(component: str, stage: str) -> str:
        """Override once per flow and use the same rule for result selection."""
        return component + "-" + stage

    def _prepare_recipe(self) -> None:
        super()._prepare_recipe()
        if self.inputs:
            groups = tuple(tuple(group) for group in self.input_types())
            validate_inputs(stage_key(self.stage), groups, self.upstream.keys())
        self.name, self.version, self.upstream_refs = stage_references(self)

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        record = super()._publication_input(payload)
        record.component = self.component
        record.stage = self.stage
        record.upstream = self.upstream_refs
        return record
