"""Conan recipe bases for projects that declare their Vectra manifest in Python."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast

from conan import ConanFile  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from .._internal.dependency_graph import Graph
from .._internal.recipe import publication_for
from .._internal.rtl.manifest import PACKAGED_SOURCES_MANIFEST, SourcesManifest
from .._internal.rtl.metadata import RtlConfiguration
from .errors import InvalidPackage
from .records import JSON, ComponentKind, LocalRecord, Record, Ref
from .rtl import RtlMetadata

if TYPE_CHECKING:
    from .catalog import Catalog


def _pin_locked_refs(
    dependencies: tuple[Ref, ...], inputs: tuple[Record, ...], *, group: str
) -> tuple[Ref, ...]:
    pins = {record.ref.without_revision(): record.ref for record in inputs}
    if pins.keys() - {dep.without_revision() for dep in dependencies}:
        raise InvalidPackage(f"Publication requires all {group} references")
    resolved = []
    for reference in dependencies:
        exact = pins.get(reference.without_revision(), reference)
        if reference.revision is not None and exact != reference:
            raise InvalidPackage(f"Publication {group} {reference} disagrees with locked {exact}")
        resolved.append(exact)
    return tuple(resolved)


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Set Conan's ``name`` and ``version`` and declare exact version requirements in
    ``requires_packages``. A downstream recipe can declare inputs in ``upstream``
    as exact reference strings or ``Ref`` values and inherit its version from
    the first input. Vectra exports the recipe with the metadata and files
    supplied at publication. Set ``component_kind`` on a primary component.
    Primary components pin their shared requirements
    from the adjacent ``conan.lock``. Downstream stages inherit them through
    ``upstream`` and use ``requires_packages`` for their own inputs.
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
    def record(self) -> LocalRecord:
        """Describe local artifacts and the SCM checkout declared by this recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version or declare an upstream release")
        kind = self.component_kind
        if kind is not None and self.upstream:
            raise InvalidPackage("A primary package cannot declare upstream stages")
        directory = Path(self.recipe_folder)
        return LocalRecord(
            Ref(f"{self.name}/{self.version}"),
            self._package_payload(),
            source=directory if self.track_sources else None,
            files={name: directory / path for name, path in self._artifact_paths().items()},
            component_kind=kind,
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
        """Get direct inputs with their resolved revisions using the project lockfile."""
        refs = self._references
        return dict(zip(refs, self._resolve(catalog).get(refs), strict=True)) if refs else {}

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def publish(
        self,
        catalog: Catalog,
        *,
        record: LocalRecord | None = None,
        dependencies: tuple[Ref, ...] | None = None,
    ) -> Record:
        """Publish the recipe with its declared or flow-produced files and requirements."""
        authored = self.record
        record = authored if record is None else record
        if record.ref != authored.ref:
            raise InvalidPackage(f"Publication must use the recipe coordinates {authored.ref}")
        if record.source is None and authored.source is not None:
            record = replace(record, source=authored.source)
        requirements = self._references if dependencies is None else dependencies
        if self.upstream:
            record, requirements = self._result_publication(catalog, record, requirements)
        else:
            record = self._primary_publication(authored, record)
            if record.component_kind is not None:
                requirements = self._component_requirements(catalog, requirements)
        return catalog.publish(
            Path(self.recipe_folder) / "conanfile.py",
            record,
            dependencies=requirements,
            lockfile=self.lockfile,
        )

    def _component_requirements(
        self, catalog: Catalog, requirements: tuple[Ref, ...]
    ) -> tuple[Ref, ...]:
        declared = self._references
        if {ref.without_revision() for ref in requirements} != {
            ref.without_revision() for ref in declared
        }:
            raise InvalidPackage("A primary package must publish its declared dependencies")
        if not declared:
            return requirements
        inputs = self._locked_inputs(catalog, declared)
        return _pin_locked_refs(requirements, inputs, group="component input")

    @staticmethod
    def _primary_publication(authored: LocalRecord, record: LocalRecord) -> LocalRecord:
        if record.primary_ref is not None:
            raise InvalidPackage("A result recipe must declare upstream stages")
        if authored.component_kind is None or record.component_kind == authored.component_kind:
            return record
        if record.component_kind is not None:
            raise InvalidPackage("Publication component kind disagrees with the primary recipe")
        return replace(record, component_kind=authored.component_kind)

    def _result_publication(
        self, catalog: Catalog, record: LocalRecord, dependencies: tuple[Ref, ...]
    ) -> tuple[LocalRecord, tuple[Ref, ...]]:
        upstream = self._locked_inputs(catalog, self._upstream_refs)
        if any(parent.primary_ref is None for parent in upstream):
            raise InvalidPackage("Every upstream requires a published primary release")
        lineages = {(parent.primary_ref, parent.component_kind) for parent in upstream}
        if len(lineages) != 1:
            raise InvalidPackage("Upstream stages must identify one exact primary release")
        ((primary, kind),) = lineages
        if record.primary_ref not in (None, primary) or record.component_kind not in (None, kind):
            raise InvalidPackage("Publication lineage disagrees with locked upstream stages")
        return (
            replace(record, primary_ref=primary, component_kind=kind),
            _pin_locked_refs(dependencies, upstream, group="upstream"),
        )

    def _locked_inputs(self, catalog: Catalog, references: tuple[Ref, ...]) -> tuple[Record, ...]:
        graph = self._resolve(catalog)
        for record in graph.records:
            if isinstance(record, Record) and record.is_editable:
                raise InvalidPackage(f"Publication cannot use editable input {record.ref}")
        inputs = []
        for reference in references:
            record = graph.info(reference)
            if not isinstance(record, Record) or record.ref.revision is None:
                raise InvalidPackage(
                    f"Publication input {reference} needs an exact published revision"
                )
            inputs.append(record)
        return tuple(inputs)

    def _resolve(self, catalog: Catalog) -> Graph:
        return Graph(
            catalog,
            self.record,
            lockfile=self.lockfile,
            recipe_file=Path(self.recipe_folder) / "conanfile.py",
        )

    def _package_payload(self) -> JSON:
        if self.stage is None:
            return self.payload
        if self.payload is not None and not isinstance(self.payload, Mapping):
            raise InvalidPackage("A stage recipe needs an object payload")
        return {**(self.payload or {}), "stage": self.stage}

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
        record = self.record
        self.conan_data = {
            **data,
            "requires": [str(ref) for ref in self._references],
            "record": json.loads(record.to_json()),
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
        publication.write_record(Path(self.export_folder))
        update_conandata(
            self,
            {"ref": str(publication.record.ref), "requires": list(publication.requirements)},
        )
        if (source := publication.record.source) is not None:
            git = Git(self, str(source))
            url, commit = git.get_url_and_commit(repository=True)
            root = Path(git.get_repo_root()).resolve()
            recipe = publication.recipe_file.parent
            directory = recipe if recipe.is_relative_to(root) else source
            scm = {
                "url": url,
                "commit": commit,
                "recipe_dir": directory.relative_to(root).as_posix(),
            }
            update_conandata(self, {"scm": scm})

    def source(self) -> None:
        """Retrieve the published Git checkout when Conan requests sources."""
        if (self.conan_data or {}).get("scm"):
            Git(self, "source").checkout_from_conandata_coordinates()

    def package_id(self) -> None:
        """The recipe revision identifies this already-built set of artifacts."""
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
    rtl: ClassVar[RtlMetadata | None] = None

    def _artifact_paths(self) -> Mapping[str, str]:
        manifest = PACKAGED_SOURCES_MANIFEST
        if not self.track_sources and (Path(self.recipe_folder) / manifest).is_file():
            return {manifest: manifest, **self.artifacts}
        return self.artifacts

    def _package_payload(self) -> JSON:
        payload = super()._package_payload()
        kind = self.component_kind
        macro = kind is not None and kind.is_macro
        if self.rtl is None and not macro:
            return payload
        rtl = self._rtl_payload(self.rtl or RtlMetadata(), macro=macro)
        return {**cast(Mapping[str, JSON], payload), "rtl": rtl}

    def _rtl_payload(self, metadata: RtlMetadata, *, macro: bool) -> dict[str, JSON]:
        top, target = metadata.top, metadata.target
        if macro:
            sources = self._release_sources()
            selected = sources.select(target, self.name)
            target = target or sources.default_target
            if top is None and len(selected.tops) == 1:
                top = selected.tops[0]
            if top is None:
                raise InvalidPackage("A hard macro requires a fixed RTL top")
        rtl: dict[str, JSON] = {"target": target}
        if top is not None:
            rtl["top"] = top
        RtlConfiguration.from_payload({"rtl": rtl})
        return rtl

    def _release_sources(self) -> SourcesManifest:
        root = Path(self.recipe_folder).resolve()
        manifest = self._artifact_paths().get(PACKAGED_SOURCES_MANIFEST)
        if not self.track_sources and manifest is not None:
            path = root / manifest
            return SourcesManifest.load(path.parent.resolve(), manifest_path=path)
        return SourcesManifest.load(root)


__all__ = ["PackageRecipe", "RtlRecipe"]
