"""Conan recipe bases for projects that declare their Vectra manifest in Python."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast

from conan import ConanFile  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from .._internal.conan.lockfile import validate_release_lockfile
from .._internal.dependency_graph import Graph
from .._internal.publication import PackageInput, publication_for, publish
from .._internal.rtl.model import RtlTarget
from .._internal.rtl.sources.manifest import SourcesManifest
from .._internal.rtl.sources.paths import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from .config import CONFIG_FILENAME
from .errors import InvalidPackage
from .records import JSON, ComponentKind, Record, Ref

if TYPE_CHECKING:
    from .catalog import Catalog


def _pin_locked_refs(
    dependencies: tuple[Ref, ...], inputs: tuple[Record, ...], *, group: str
) -> tuple[Ref, ...]:
    pins = {record.ref.without_revision(): record.ref for record in inputs}
    if pins.keys() != {dep.without_revision() for dep in dependencies}:
        raise InvalidPackage(f"A {group} must publish its declared dependencies")
    resolved = []
    for reference in dependencies:
        exact = pins[reference.without_revision()]
        if reference.revision is not None and exact != reference:
            raise InvalidPackage(f"Publication input {reference} disagrees with locked {exact}")
        resolved.append(exact)
    return tuple(resolved)


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Set Conan's ``name`` and ``version`` and declare exact version requirements in
    ``requires_packages``. A downstream recipe can declare inputs in ``upstream``
    as exact reference strings or ``Ref`` values and inherit its version from
    the first input. Vectra exports the recipe with the metadata and files
    supplied at publication. Set ``component_kind`` on a primary component.
    Publication pins the declared inputs from the adjacent ``conan.lock``.
    Downstream stages inherit component requirements through ``upstream`` and
    use ``requires_packages`` for their own inputs.
    """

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
        """Conan hook for sharing the upstream release version."""
        if self.version is None and self.upstream:
            self.version = self._upstream_refs[0].version

    @property
    def _package_ref(self) -> Ref:
        """The package coordinates declared by the working recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version or declare an upstream release")
        if self.component_kind is not None and self.upstream:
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
        return (*self._upstream_refs, *additional)

    def dependency_packages(self, catalog: Catalog) -> dict[Ref, Record]:
        """Resolve the locked graph and fetch artifacts only for direct inputs."""
        refs = self._references
        if not refs:
            return {}
        graph = self._resolve(catalog)
        return {ref: graph.artifact(ref) for ref in refs}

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
        external_names: frozenset[str] = frozenset(),
        dependencies: tuple[Ref, ...] | None = None,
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
        inputs = self._locked_inputs(catalog, declared) if declared else ()
        requirements = _pin_locked_refs(
            declared if dependencies is None else dependencies, inputs, group="package"
        )
        if self.upstream:
            record = self._result_publication(record, inputs[: len(self.upstream)])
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

    def _result_publication(
        self, record: PackageInput, upstream: tuple[Record, ...]
    ) -> PackageInput:
        if any(parent.primary_ref is None for parent in upstream):
            raise InvalidPackage("Every upstream requires a published primary release")
        lineages = {(parent.primary_ref, parent.component_kind) for parent in upstream}
        if len(lineages) != 1:
            raise InvalidPackage("Upstream stages must identify one exact primary release")
        ((primary, kind),) = lineages
        return replace(record, primary_ref=primary, component_kind=kind)

    def _locked_inputs(self, catalog: Catalog, references: tuple[Ref, ...]) -> tuple[Record, ...]:
        graph = self._resolve(catalog)
        for record in graph.records:
            if record.is_editable:
                raise InvalidPackage(f"Publication cannot use editable input {record.ref}")
        inputs = []
        for reference in references:
            record = graph.info(reference)
            if record.ref.revision is None:
                raise InvalidPackage(
                    f"Publication input {reference} needs an exact published revision"
                )
            inputs.append(record)
        return tuple(inputs)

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
        publication = publication_for(Path(self.recipe_folder))
        if publication is None:
            raise InvalidPackage("Use PackageRecipe.publish() to export a Vectra package")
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
        if (self.conan_data or {}).get("scm"):
            Git(self, "source").checkout_from_conandata_coordinates()

    def package_id(self) -> None:
        """Let the package's own Conan options select its binary."""
        self.info.requires.clear()

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        publication = publication_for(Path(self.recipe_folder))
        if publication is None:
            raise InvalidPackage("Use PackageRecipe.publish() to export a Vectra package")
        publication.copy_files(Path(self.package_folder) / "artifacts")


class RtlRecipe(PackageRecipe):
    """Publish a Git-backed RTL project with optional typed RTL metadata."""

    stage = "rtl"
    track_sources = True
    component_kind = ComponentKind.SOFT_IP

    def source_variables_hook(self, _root: Path) -> Mapping[str, str]:
        """Provide path variable overrides for this component's source manifest.

        Called when the flow resolves RTL inputs. The root is the directory
        containing the manifest in the checkout or Conan package. The returned
        values take precedence over the process environment for this component.
        """
        return {}

    def _artifact_paths(self) -> Mapping[str, str]:
        if self.track_sources:
            return self.artifacts
        root = Path(self.recipe_folder)
        paths = dict(self.artifacts)
        for name in (PACKAGED_SOURCES_MANIFEST, CONFIG_FILENAME):
            if (root / name).is_file():
                paths.setdefault(name, name)
        return paths

    def _set_publication_files(
        self,
        record: PackageInput,
        files: Mapping[str, Path] | None,
        external_names: frozenset[str],
    ) -> None:
        declared = record.files
        super()._set_publication_files(record, files, external_names)
        if not self.track_sources:
            for name in (PACKAGED_SOURCES_MANIFEST, CONFIG_FILENAME):
                self._include_manifest(record, name, declared.get(name))

    @staticmethod
    def _include_manifest(record: PackageInput, name: str, manifest: Path | None) -> None:
        supplied = record.files.get(name)
        if (
            supplied is not None
            and supplied != manifest
            and (manifest is None or supplied.expanduser().resolve() != manifest.resolve())
        ):
            raise InvalidPackage(f"Publication must use the declared {name}")
        if manifest is not None:
            if name in record.external_names:
                raise InvalidPackage(f"{name} must be included in the Conan package")
            record.files[name] = manifest

    def _package_payload(self, payload: JSON = None) -> JSON:
        data = super()._package_payload(payload)
        if isinstance(data, Mapping) and "rtl" in data:
            raise InvalidPackage("RtlRecipe reserves the 'rtl' payload field for sources.yaml")
        kind = self.component_kind
        if kind is None or not kind.is_macro:
            return data
        return {**cast(Mapping[str, JSON], data), "rtl": {"top": self._release_top()}}

    def _release_top(self) -> str:
        sources = self._release_sources()
        tops = {
            top
            for name in (RtlTarget.SYNTH, RtlTarget.FPGA, RtlTarget.VERIF)
            for top in sources.select(name).definition.tops or ()
        }
        if len(tops) != 1:
            raise InvalidPackage(
                f"A hard macro or compiled memory requires exactly one unique RTL top across "
                f"synth, fpga and verif in {SOURCES_MANIFEST}"
            )
        return tops.pop()

    def _release_sources(self) -> SourcesManifest:
        root = Path(self.recipe_folder).resolve()
        if self.track_sources:
            return SourcesManifest.load(root)
        manifest = self._artifact_paths().get(PACKAGED_SOURCES_MANIFEST)
        if manifest is None:
            return SourcesManifest()
        path = root / manifest
        return SourcesManifest.load(path.parent.resolve(), manifest_path=path)


__all__ = ["PackageRecipe", "RtlRecipe"]
