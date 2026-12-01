"""Operations on one local package or one published package reference."""

from __future__ import annotations

from dataclasses import replace
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ..api.errors import Conflict, InvalidPackage, NotFound
from ..api.records import LocalRecord, Record, Ref
from .graph import GraphData, ResolvedConanGraph
from .recipe import ConsumerRecipe, LocalRecipe, StoredRecipe
from .references import from_conan_reference, to_conan_reference
from .types import NativePackage

if TYPE_CHECKING:
    from ..api.catalog import Catalog


class StoredPackage:
    """A package Ref with recipes retained only for the current operation."""

    def __init__(self, catalog: Catalog, ref: Ref) -> None:
        to_conan_reference(ref)
        self.ref = ref
        self._catalog = catalog
        self._client = self._catalog._client
        self._recipes: dict[Ref, StoredRecipe] = {}
        self._resolved: dict[Ref, Ref] = {}

    def recipe(self) -> StoredRecipe:
        return self._load(str(self.ref))

    def record_at(
        self,
        reference: str,
        *,
        directory: Path,
        native: NativePackage | None = None,
    ) -> Record:
        """Read metadata from the recipe already selected by Conan."""
        return self._load(reference, directory=directory, native=native).record

    def info(self) -> Record:
        return self.recipe().record

    def get(self) -> Record:
        return self._get(with_sources=False)

    def get_with_sources(self) -> Record:
        return self._get(with_sources=True)

    def resolved_graph(self, lockfile: Path | None) -> PackageGraph:
        """Resolve the stored root itself, retaining its exact revision and metadata."""
        with TemporaryDirectory(prefix="vectra-resolve-") as temporary:
            directory = Path(temporary)
            ConsumerRecipe((str(self.ref),)).write(directory)
            native = self._client.graph(
                directory,
                lockfile=lockfile,
                update=(
                    self.ref.revision is None
                    and lockfile is None
                    and self._client.remote is not None
                ),
            )
        graph = ResolvedConanGraph(native)
        reference = graph.direct_references[0]
        ref = from_conan_reference(reference)
        record = self.record_at(
            reference,
            directory=graph.recipe_directory(ref),
            native=graph.package(ref) if reference in graph.editable_references else None,
        )
        # Later fetches must reuse Conan's choice, including an older locked root.
        self._resolved[self.ref.without_revision()] = record.ref
        return PackageGraph(self._catalog, record, graph, packages={record.ref: self})

    def _get(self, *, with_sources: bool) -> Record:
        if self._client.editable(str(self.ref)) is not None:
            working_graph = self.resolved_graph(None)
            return (
                working_graph.get_with_sources((self.ref,))
                if with_sources
                else working_graph.get((self.ref,))
            )[0]
        recipe = self.recipe()
        fetch_source = with_sources and recipe.has_source
        if not recipe.record.file_names and not fetch_source:
            return recipe.record._with_contents()
        with TemporaryDirectory(prefix="vectra-install-") as temporary:
            graph = ResolvedConanGraph(
                self._client.install(recipe.reference, Path(temporary), with_sources=fetch_source)
            )
            self._read_records(graph)
            recipe = self._recipes[graph.package_ref(self.ref)]
            return recipe.installed(graph.package(recipe.record.ref), with_sources=fetch_source)

    def _read_records(self, graph: ResolvedConanGraph) -> None:
        for reference in graph.references:
            ref = from_conan_reference(reference)
            self.record_at(
                reference,
                directory=graph.recipe_directory(ref),
                native=graph.package(ref) if reference in graph.editable_references else None,
            )

    def _resolve_ref(self, ref: Ref) -> Ref:
        if ref.revision is not None:
            return ref
        if ref not in self._resolved:
            revisions = self._client.index(f"{ref}*#latest").get(str(ref))
            if revisions is None or not revisions.revisions:
                raise NotFound(ref)
            revision = next(iter(revisions.revisions))
            self._resolved[ref] = from_conan_reference(f"{ref}#{revision}")
        return self._resolved[ref]

    def _load(
        self,
        reference: str,
        *,
        directory: Path | None = None,
        native: NativePackage | None = None,
    ) -> StoredRecipe:
        ref = from_conan_reference(reference)
        if ref in self._recipes and (native is None or self._recipes[ref].is_editable):
            return self._recipes[ref]
        if directory is None:
            ref = self._resolve_ref(ref)
        if ref not in self._recipes or native is not None:
            if directory is None:
                directory = self._client.download_recipe(str(ref))
            self._recipes[ref] = StoredRecipe(directory, reference=str(ref), native=native)
        return self._recipes[ref]


class PackageGraph:
    """A resolved local or published root with shared recipe and installation caches."""

    def __init__(
        self,
        catalog: Catalog,
        record: LocalRecord | Record,
        graph: ResolvedConanGraph,
        *,
        packages: dict[Ref, StoredPackage],
    ) -> None:
        self.record = record
        self.graph = graph
        self._catalog = catalog
        self._client = self._catalog._client
        self._packages = dict(packages)
        self._fetched: dict[Ref, Record] = {}

        self.result: GraphData = self.graph.result(
            self.record, self._read_records(self.graph.references)
        )
        editables = tuple(
            self._packages[ref].recipe().installed(self.graph.package(ref), with_sources=True)
            for ref in self._packages
            if str(ref) in self.graph.editable_references
        )
        if any(
            record.source is not None and record.source.is_relative_to(self._client.cache_directory)
            for record in editables
        ):
            raise InvalidPackage("Working package sources point into package storage")
        self._fetched.update((record.ref, record) for record in editables)

    def artifact(self) -> Record:
        ref = self.record.ref
        recipe = self._packages[ref].recipe()
        if recipe.is_editable:
            return self.get((ref,))[0]
        if not recipe.record.file_names:
            return recipe.record._with_contents()
        directory = self._client.download_binary(self.graph.binary_reference(ref))
        return recipe.artifact(directory)

    def create_lockfile(self, path: str | Path) -> Path:
        output = Path(path).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        self._client.save_lockfile(self.graph.native, output)
        return output

    def get(self, refs: tuple[Ref, ...]) -> tuple[Record, ...]:
        return self._get(refs, with_sources=False)

    def get_with_sources(self, refs: tuple[Ref, ...]) -> tuple[Record, ...]:
        return self._get(refs, with_sources=True)

    def _get(self, refs: tuple[Ref, ...], *, with_sources: bool) -> tuple[Record, ...]:
        selected = tuple(dict.fromkeys(self.resolve_ref(ref) for ref in refs))
        if any(ref not in self._packages for ref in selected):
            raise InvalidPackage("Only published dependencies of this graph can be fetched")
        missing = tuple(
            ref for ref in selected if self._needs_fetch(ref, with_sources=with_sources)
        )
        if missing:
            recipes = tuple(self._packages[ref].recipe() for ref in missing)
            required = tuple(
                recipe
                for recipe in recipes
                if recipe.record.file_names or (with_sources and recipe.has_source)
            )
            records = {
                recipe.record.ref: recipe.record._with_contents()
                for recipe in recipes
                if not recipe.record.file_names
            }
            if required:
                records.update(
                    (record.ref, record)
                    for record in self._install(required, with_sources=with_sources)
                )
            self._fetched.update(records)
        return tuple(self._fetched[ref] for ref in selected)

    @cached_property
    def _resolved_refs(self) -> dict[Ref, Ref]:
        return {record.ref.without_revision(): record.ref for record in self.result[0]}

    def resolve_ref(self, ref: Ref) -> Ref:
        """Match a requested reference against this graph's fixed revision selection."""
        resolved = self._resolved_refs.get(ref.without_revision())
        if resolved is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and resolved.revision != ref.revision:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return resolved

    def _needs_fetch(self, ref: Ref, *, with_sources: bool) -> bool:
        record = self._fetched.get(ref)
        if record is None:
            return True
        return with_sources and record.has_source and record.source is None

    def _install(
        self, recipes: tuple[StoredRecipe, ...], *, with_sources: bool
    ) -> tuple[Record, ...]:
        selected = {recipe.record.ref for recipe in recipes if with_sources and recipe.has_source}
        sources = {str(ref): ref in selected for ref in self._packages}
        with TemporaryDirectory(prefix="vectra-batch-") as temporary:
            directory = Path(temporary)
            ConsumerRecipe(tuple(recipe.reference for recipe in recipes)).write(directory)
            self._client.save_lockfile(self.graph.native, directory / "conan.lock")
            installed = ResolvedConanGraph(self._client.install_project(directory, sources))
            self._check_install(installed, recipes)
            return tuple(
                recipe.installed(
                    installed.package(recipe.record.ref),
                    with_sources=with_sources and recipe.has_source,
                )
                for recipe in recipes
            )

    def _check_install(
        self, installed: ResolvedConanGraph, recipes: tuple[StoredRecipe, ...]
    ) -> None:
        references = set(installed.references)
        if installed.editable_references != self.graph.editable_references.intersection(references):
            raise Conflict("Workspace changed; resolve the project again")
        if not references.issubset(self.graph.references) or not all(
            recipe.reference in references for recipe in recipes
        ):
            raise Conflict("Installed dependencies differ from the resolved graph")

    def _read_records(self, references: tuple[str, ...]) -> tuple[Record, ...]:
        records = []
        for reference in dict.fromkeys(references):
            ref = from_conan_reference(reference)
            if ref not in self._packages:
                self._packages[ref] = StoredPackage(self._catalog, ref)
            records.append(
                self._packages[ref].record_at(
                    reference,
                    directory=self.graph.recipe_directory(ref),
                    native=self.graph.package(ref)
                    if reference in self.graph.editable_references
                    else None,
                )
            )
        return tuple(records)


class LocalPackage:
    """One working local record and a fixed set of requirements for this operation."""

    def __init__(
        self,
        catalog: Catalog,
        record: LocalRecord,
        *,
        dependencies: tuple[Ref, ...],
        lockfile: Path | None,
        recipe_file: Path | None = None,
    ) -> None:
        self._catalog = catalog
        self._client = catalog._client
        self.lockfile = lockfile.expanduser().absolute() if lockfile is not None else None
        self.record = self._prepare(record)
        self.dependencies = self._references(dependencies)
        self._recipe_file = recipe_file.expanduser().absolute() if recipe_file is not None else None

    @cached_property
    def graph(self) -> ResolvedConanGraph:
        recipe = LocalRecipe(
            self.record, tuple(map(str, self.dependencies)), recipe_file=self._recipe_file
        )
        with TemporaryDirectory(prefix="vectra-resolve-") as temporary:
            directory = Path(temporary)
            recipe.write_for_resolution(directory)
            update = (
                self.lockfile is None
                and self._client.remote is not None
                and any(dep.revision is None for dep in self.dependencies)
            )
            native = self._client.graph(directory, lockfile=self.lockfile, update=update)
            return ResolvedConanGraph(native)

    @cached_property
    def resolved(self) -> PackageGraph:
        return PackageGraph(self._catalog, self.record, self.graph, packages={})

    def publish(self, *, resolved: ResolvedConanGraph | None = None) -> Record:
        record = self._publication_record()
        if resolved is None and self.dependencies:
            resolved = self.resolved.graph
        recipe = LocalRecipe(
            record, tuple(map(str, self.dependencies)), recipe_file=self._recipe_file
        )
        with TemporaryDirectory(prefix="vectra-publish-") as temporary:
            directory = Path(temporary)
            recipe.write(directory)
            recipe.copy_files(directory)
            lockfile = self.lockfile
            if resolved is not None:
                lockfile = directory / "conan.lock"
                self._client.save_lockfile(resolved.native, lockfile)
            return self._export(directory, lockfile=lockfile)

    def _prepare(self, record: LocalRecord) -> LocalRecord:
        if not isinstance(record, LocalRecord):
            raise InvalidPackage("Expected one LocalRecord")
        to_conan_reference(record.ref)
        if record.ref.revision is not None:
            raise InvalidPackage("A local package root must not specify a revision")
        if record.source is not None:
            record.source = record.source.expanduser().absolute()
        for name, path in record.files.items():
            record.files[name] = path.expanduser().absolute()
        return record

    def _references(self, dependencies: tuple[Ref, ...]) -> tuple[Ref, ...]:
        if any(not isinstance(dep, Ref) for dep in dependencies):
            raise InvalidPackage("Dependencies must be Ref values")
        logical = {dep.without_revision() for dep in dependencies}
        if len(logical) != len(dependencies):
            raise InvalidPackage("Duplicate dependency")
        if self.record.ref in logical:
            raise InvalidPackage("A package cannot depend on itself")
        return tuple(dependencies)

    def _publication_record(self) -> LocalRecord:
        files: dict[str, Path] = {}
        for name, path in self.record.files.items():
            local = self._local_path(path)
            if not local.is_file():
                raise InvalidPackage(f"Artifact is not a regular file: {path}")
            if any(name.startswith(other + "/") or other.startswith(name + "/") for other in files):
                raise InvalidPackage("Artifact paths cannot overlap")
            files[name] = local
        source = self.record.source
        if source is not None:
            source = self._local_path(source)
            if not source.is_dir():
                raise InvalidPackage("Git source path must be a repository directory")
        return replace(self.record, source=source, files=files)

    def _export(self, directory: Path, *, lockfile: Path | None) -> Record:
        native = self._client.export_package(directory, lockfile=lockfile)
        reference = native.root.ref
        if reference is None:
            raise InvalidPackage("Conan did not return the exported recipe reference")
        pinned = reference.repr_notime()
        recipe = StoredRecipe(self._client.cache_path(pinned), reference=pinned)
        installed = recipe.installed(native.root.conanfile, with_sources=False)
        self._client.upload(pinned)
        return installed

    @staticmethod
    def _local_path(path: Path) -> Path:
        try:
            return path.expanduser().resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise InvalidPackage(f"Publication input does not exist: {path}") from exc
