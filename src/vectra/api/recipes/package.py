"""Common Conan hooks for component packages and downstream stages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.log_sections import error_detail
from ..._internal.packages.graph import Graph
from ..._internal.publication.dependencies import pin_dependencies, upstream_history
from ..._internal.publication.inputs import PackageInput, publication_for, require_publication
from ..._internal.publication.release import publish
from ..errors import InvalidPackage
from ..records import JSON, ComponentKind, Record, Ref
from ..stages import StageLock, StagePins

if TYPE_CHECKING:
    from ..catalog import Catalog


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Set Conan's ``name`` and ``version`` and declare exact version requirements in
    ``requires_packages``. A downstream recipe can declare inputs in ``upstream``
    as exact reference strings or ``Ref`` values and inherit its version from
    the first input. Vectra exports the recipe with the metadata and files
    supplied at publication. Set ``primary = True`` or ``component_kind`` on a primary.
    Publication pins the declared inputs from the adjacent ``conan.lock``.
    Downstream stages inherit component requirements through ``upstream`` and
    use ``requires_packages`` for their own inputs. References to other
    components must use their two-part primary names.
    """

    primary = False
    stage_selection: ClassVar[Mapping[str, Mapping[str, str]]] = {}
    stage: ClassVar[str | None] = None
    upstream: ClassVar[Mapping[str, Ref | str]] = {}
    requires_packages: ClassVar[tuple[str, ...]] = ()
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False
    component_kind: ClassVar[ComponentKind | None] = None

    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    def set_version(self) -> None:
        """Default to the first upstream version when no stage version is supplied."""
        if self.version is None and self.upstream:
            self.version = self._upstream_refs[0].version

    @property
    def is_primary(self) -> bool:
        return self.primary or self.component_kind is not None

    @property
    def stage_lockfile(self) -> Path:
        if not self.is_primary:
            raise InvalidPackage("Only primary recipes own vectra.lock")
        return Path(self.recipe_folder) / "vectra.lock"

    def stage_inputs(self, catalog: Catalog) -> dict[Ref, str]:
        """Primary dependencies and package IDs, without fetching artifacts."""
        graph = self._resolve(catalog)
        return {
            item.ref: graph.package_id(item.ref)
            for item in graph.records
            if item.is_primary and item.ref != graph.root_ref
        }

    @property
    def _package_ref(self) -> Ref:
        """The package coordinates declared by the working recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version or declare an upstream release")
        if self.stage_selection and not self.is_primary:
            raise InvalidPackage("Only a primary recipe can declare stage_selection")
        if self.is_primary and self.upstream:
            raise InvalidPackage("A primary package cannot declare upstream stages")
        return Ref(f"{self.name}/{self.version}")

    def _declared_files(self) -> dict[str, Path]:
        directory = Path(self.recipe_folder)
        return {name: directory / path for name, path in self._artifact_paths().items()}

    def _publication_input(self, payload: JSON = None) -> PackageInput:
        return PackageInput(
            self._package_ref,
            self._package_payload(payload),
            source=Path(self.recipe_folder) if self.track_sources else None,
            files=self._declared_files(),
            component_kind=self.component_kind,
            primary=self.primary,
            stage_selection=self.stage_selection,
        )

    def _artifact_paths(self) -> Mapping[str, str]:
        return self.artifacts

    @property
    def _upstream_refs(self) -> tuple[Ref, ...]:
        return tuple(
            value if isinstance(value, Ref) else Ref(value) for value in self.upstream.values()
        )

    @property
    def _references(self) -> tuple[Ref, ...]:
        """Direct dependencies declared in the recipe."""
        additional = tuple(
            value if isinstance(value, Ref) else Ref(value) for value in self.requires_packages
        )
        refs = (*self._upstream_refs, *additional)
        owner = self._package_ref.component_name
        for ref in refs:
            if ref.component_name != owner:
                ref.require_primary_name()
        return refs

    def _validate_inputs(self, graph: Graph) -> None:
        parents = {
            name: graph.info(ref)
            for name, ref in zip(self.upstream, self._upstream_refs, strict=True)
        }
        if any(parent.lineage for parent in parents.values()):
            upstream_history(PackageInput(self._package_ref), parents, graph)

    def dependency_packages(self, catalog: Catalog) -> dict[Ref, Record]:
        """Resolve the locked graph and fetch artifacts only for direct inputs."""
        refs = self._references
        if not refs:
            return {}
        graph = self._resolve(catalog)
        self._validate_inputs(graph)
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
        external_names: frozenset[str] = frozenset(),
        dependencies: tuple[Ref, ...] | None = None,
        stage_selections: Mapping[str, StagePins] | None = None,
    ) -> Record:
        """Publish the declared files or the supplied outputs with their resolved inputs.

        Names in ``external_names`` point to files on shared storage. Pass the
        exact references used by the tool to check them against the lockfile.
        Packaged RTL retains its declared source manifest with supplied outputs.
        """
        record = self._publication_input(payload)
        self._set_publication_files(record, files, external_names)
        validate_release_lockfile(self.lockfile)
        declared = self._references
        graph = self._resolve(catalog) if declared else None
        if self.is_primary and self.stage_lockfile.exists():
            record.stage_lock = StageLock.load(self.stage_lockfile)
        if stage_selections and not self.upstream:
            raise InvalidPackage("Only downstream stages can report consumed stage results")
        record.stage_selections = stage_selections or {}
        record, requirements = pin_dependencies(
            record, graph, declared, dependencies=dependencies, upstream=tuple(self.upstream)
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

    def _package_payload(self, payload: JSON = None) -> JSON:
        data = self.payload if payload is None else payload
        if self.stage is None:
            return data
        if data is not None and not isinstance(data, Mapping):
            raise InvalidPackage("A stage recipe needs an object payload")
        return {**(data or {}), "stage": self.stage}

    def init(self) -> None:
        """Expose metadata and local paths for an editable Conan project."""
        data = self.conan_data or {}
        publication = publication_for(Path(self.recipe_folder))
        if publication is not None:
            if self.name is None:
                self.name = publication.record.ref.package_name
            if self.version is None:
                self.version = publication.record.ref.version
            self.conan_data = {**data, "requires": list(publication.requirements)}
            return
        if "requires" in data:
            return
        self.set_version()
        record = self._publication_input()
        self.conan_data = {
            **data,
            "requires": [str(ref) for ref in self._references],
            "vectra": record._metadata(),
            "files": {name: str(path) for name, path in record.files.items()},
        }

    def requirements(self) -> None:
        """Declare the requirements on the working recipe or published snapshot."""
        references = cast(list[str], (self.conan_data or {}).get("requires", []))
        for reference in references:
            self.requires(reference)

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]

    def export(self) -> None:
        """Write publication metadata directly into Conan's recipe export."""
        publication = require_publication(Path(self.recipe_folder))
        data: dict[str, JSON] = {
            "requires": list(publication.requirements),
            "vectra": publication.metadata,
        }
        if type(self).options:
            data["configurable"] = True
        if (source := publication.record.source) is not None:
            git = Git(self, str(source))
            url, commit = git.get_url_and_commit(repository=True)
            root = Path(git.get_repo_root()).resolve()
            recipe = publication.recipe_file.parent
            directory = recipe if recipe.is_relative_to(root) else source
            data["scm"] = {
                "url": url,
                "commit": commit,
                "recipe_dir": directory.relative_to(root).as_posix(),
            }
        update_conandata(self, data)

    def source(self) -> None:
        """Retrieve the published Git checkout when Conan requests sources."""
        if not (self.conan_data or {}).get("scm"):
            return
        try:
            Git(self, "source").checkout_from_conandata_coordinates()
        except Exception as error:
            # Conan can drop the recipe name for hooks inherited outside conanfile.py.
            detail = error_detail(error)
            if not isinstance(error, ConanException):
                detail = f"{type(error).__name__}: {detail}"
            raise ConanException(
                f"Git checkout failed for {self.ref.repr_notime()}: {detail}"
            ) from error

    def package_id(self) -> None:
        """Let the package's own Conan options select its binary."""
        self.info.requires.clear()

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")
