"""Conan recipe bases for projects that declare their Vectra manifest in Python."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, cast

from conan import ConanFile  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from .._internal.dependency_graph import Graph
from .._internal.recipe import publication_for
from .._internal.rtl import RtlConfiguration
from .errors import InvalidPackage
from .records import JSON, LocalRecord, Record, Ref
from .rtl import RtlMetadata

if TYPE_CHECKING:
    from .catalog import Catalog


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Set Conan's ``name`` and ``version`` and declare exact version requirements in
    ``requires_packages``. A downstream recipe can declare inputs in ``upstream``
    as exact reference strings or ``Ref`` values and inherit its version from
    the first input. Vectra exports the recipe with the metadata and files
    supplied at publication. Keep the adjacent ``conan.lock`` in Git.
    """

    stage: ClassVar[str | None] = None
    upstream: ClassVar[Mapping[str, Ref | str]] = {}
    requires_packages: ClassVar[tuple[str, ...]] = ()
    artifacts: ClassVar[Mapping[str, str]] = {}
    payload: ClassVar[JSON] = None
    track_sources: ClassVar[bool] = False

    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    def set_version(self) -> None:
        """Conan hook for sharing the upstream release version."""
        if self.version is None and self.upstream:
            first = next(iter(self.upstream.values()))
            self.version = (first if isinstance(first, Ref) else Ref(first)).version

    @property
    def record(self) -> LocalRecord:
        """Describe local artifacts and the SCM checkout declared by this recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version or declare an upstream release")
        directory = Path(self.recipe_folder)
        return LocalRecord(
            Ref(f"{self.name}/{self.version}"),
            self._package_payload(),
            source=directory if self.track_sources else None,
            files={name: directory / path for name, path in self.artifacts.items()},
        )

    @property
    def references(self) -> tuple[Ref, ...]:
        """Direct dependencies declared in the recipe."""
        return tuple(
            value if isinstance(value, Ref) else Ref(value)
            for value in (*self.upstream.values(), *self.requires_packages)
        )

    def dependency_packages(self, catalog: Catalog, *, locked: bool = True) -> dict[Ref, Record]:
        """Get direct inputs in one Conan resolution, using the recipe's lockfile.

        Each key is the reference as declared in the recipe. Each record holds
        the installed package files and the resolved reference with its revision.
        Pass ``locked=False`` only to discover flow inputs for lockfile creation.
        """
        refs = self.references
        if not refs:
            if locked:
                self._require_lockfile()
            return {}
        return dict(zip(refs, self._resolve(catalog, locked=locked).get(refs), strict=True))

    @property
    def lockfile(self) -> Path:
        """The Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def _require_lockfile(self) -> Path:
        """Return the working project's lockfile or report how to create it."""
        path = self.lockfile
        if not path.is_file():
            raise InvalidPackage(f"Missing {path}. Create it explicitly before running this recipe")
        return path

    def create_lockfile(
        self, catalog: Catalog, *, dependencies: tuple[Ref, ...] | None = None
    ) -> Path:
        """Explicitly create or refresh the lockfile alongside the recipe.

        By default Conan resolves the authored recipe. Flows can supply their
        complete set of requirements when a stage discovers additional inputs.
        """
        if dependencies is None:
            graph = self._resolve(catalog, locked=False)
        else:
            graph = Graph(catalog, self.record, dependencies=dependencies)
        return graph.create_lockfile(self.lockfile)

    def publish(
        self,
        catalog: Catalog,
        *,
        record: LocalRecord | None = None,
        dependencies: tuple[Ref, ...] | None = None,
    ) -> Record:
        """Publish the recipe with its declared or flow-produced files and requirements."""
        authored = self.record
        if record is not None and record.ref != authored.ref:
            raise InvalidPackage(f"Publication must use the recipe coordinates {authored.ref}")
        return catalog.publish(
            Path(self.recipe_folder) / "conanfile.py",
            authored if record is None else record,
            dependencies=self.references if dependencies is None else dependencies,
            lockfile=self._require_lockfile(),
        )

    def _resolve(self, catalog: Catalog, *, locked: bool = True) -> Graph:
        return Graph(
            catalog,
            self.record,
            dependencies=self.references,
            lockfile=self._require_lockfile() if locked else None,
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
            "requires": [str(ref) for ref in self.references],
            "record": json.loads(record.to_json()),
            "files": dict(self.artifacts),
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
        if publication.record.source is not None:
            Git(self, str(publication.record.source)).coordinates_to_conandata(repository=True)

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
    rtl: ClassVar[RtlMetadata | None] = None

    def _package_payload(self) -> JSON:
        payload = super()._package_payload()
        if self.rtl is None:
            return payload
        rtl: dict[str, JSON] = {"kind": self.rtl.kind.value, "targets": list(self.rtl.targets)}
        if self.rtl.top is not None:
            rtl["top"] = self.rtl.top
        RtlConfiguration.from_payload({"rtl": rtl})
        return {**cast(Mapping[str, JSON], payload), "rtl": rtl}


__all__ = ["PackageRecipe", "RtlRecipe"]
