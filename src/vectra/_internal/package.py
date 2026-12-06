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
from .recipe import Publication, StoredRecipe, publishing
from .references import from_conan_reference

if TYPE_CHECKING:
    from ..api.catalog import Catalog


def _graph_recipes(graph: ResolvedConanGraph) -> dict[Ref, StoredRecipe]:
    """Read each resolved recipe's Vectra record in Conan dependency order."""
    recipes = {}
    for reference in dict.fromkeys(graph.references):
        ref = from_conan_reference(reference)
        package = graph.package(ref)
        if package.recipe_folder is None:
            raise InvalidPackage(f"Conan did not provide the recipe directory for {ref}")
        recipes[ref] = StoredRecipe(
            Path(package.recipe_folder),
            reference=reference,
            conan_data=package.conan_data or {},
            is_editable=reference in graph.editable_references,
        )
    return recipes


class StoredPackage:
    """Look up one package in the Conan registry or active workspace."""

    def __init__(self, catalog: Catalog, ref: Ref) -> None:
        if not isinstance(ref, Ref):
            raise InvalidPackage("This operation requires a Ref with an exact version")
        self.ref = ref
        self._catalog = catalog
        self._client = catalog._client

    def recipe(self) -> StoredRecipe:
        reference = str(self.ref)
        if self.ref.revision is None:
            versions = self._client.index(f"{reference}*#latest").get(reference)
            if versions is None or not versions.revisions:
                raise NotFound(self.ref)
            reference = f"{reference}#{next(iter(versions.revisions))}"
        return StoredRecipe(self._client.download_recipe(reference), reference=reference)

    def resolved_graph(self, lockfile: Path | None) -> PackageGraph:
        """Resolve the root and dependencies using Conan's exact revision selection."""
        update = self.ref.revision is None and lockfile is None and self._client.remote is not None
        graph = ResolvedConanGraph(
            self._client.graph(requires=(str(self.ref),), lockfile=lockfile, update=update)
        )
        root = from_conan_reference(graph.direct_references[0])
        return PackageGraph(self._catalog, root, graph, lockfile=lockfile)

    def get(self, *, with_sources: bool = False) -> Record:
        if self._client.editable(str(self.ref)) is not None:
            return self.resolved_graph(None).fetch((self.ref,), with_sources=with_sources)[0]
        recipe = self.recipe()
        fetch_source = with_sources and recipe.has_source
        if not recipe.record._packaged_names and not fetch_source:
            return recipe.record._with_contents()
        graph = ResolvedConanGraph(
            self._client.install((recipe.reference,), {recipe.reference: fetch_source})
        )
        if recipe.reference in graph.editable_references:
            raise Conflict("Workspace changed; resolve the project again")
        return recipe.installed(graph.package(recipe.record.ref), with_sources=fetch_source)


class PackageGraph:
    """A resolved root and its shared recipe and installation cache."""

    def __init__(
        self,
        catalog: Catalog,
        root: LocalRecord | Ref,
        graph: ResolvedConanGraph,
        *,
        lockfile: Path | None,
    ) -> None:
        self.graph = graph
        self._lockfile = lockfile
        self._client = catalog._client
        self._recipes = _graph_recipes(graph)
        self.record = self._recipes[root].record if isinstance(root, Ref) else root
        self.result: GraphData = graph.result(
            self.record, tuple(recipe.record for recipe in self._recipes.values())
        )
        self._fetched = {
            ref: recipe.installed(graph.package(ref), with_sources=True)
            for ref, recipe in self._recipes.items()
            if recipe.is_editable
        }
        if any(
            record.source is not None and record.source.is_relative_to(self._client.cache_directory)
            for record in self._fetched.values()
        ):
            raise InvalidPackage("Working package sources point into package storage")

    @cached_property
    def topological_refs(self) -> tuple[Ref, ...]:
        """Keep Conan's dependency order for fetchable packages."""
        return tuple(self._recipes)

    def artifact(self, ref: Ref | None = None, *, allow_editable: bool = True) -> Record:
        selected = self.record.ref if ref is None else self.resolve_ref(ref)
        recipe = self._recipes[selected]
        if recipe.is_editable:
            if not allow_editable:
                raise Conflict(f"Published result {selected} is overridden by an editable package")
            return self._fetched[selected]
        if not recipe.record._packaged_names:
            return recipe.record._with_contents()
        binary = self.graph.binary_reference(selected)
        return recipe.artifact(self._client.download_binary(binary), binary)

    def create_lockfile(self, path: str | Path) -> Path:
        output = Path(path).expanduser().resolve()
        self._client.save_lockfile(self.graph.native, output)
        return output

    def fetch(self, refs: tuple[Ref, ...], *, with_sources: bool) -> tuple[Record, ...]:
        selected = tuple(dict.fromkeys(self.resolve_ref(ref) for ref in refs))
        if any(ref not in self._recipes for ref in selected):
            raise InvalidPackage("Only published dependencies of this graph can be fetched")
        ready = {}
        required = []
        for ref in selected:
            if not self._needs_fetch(ref, with_sources=with_sources):
                continue
            recipe = self._recipes[ref]
            if recipe.record._packaged_names or (with_sources and recipe.has_source):
                required.append(recipe)
            else:
                ready[ref] = recipe.record._with_contents()
        if required:
            ready.update((record.ref, record) for record in self._install(required, with_sources))
        self._fetched.update(ready)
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

    def _install(self, recipes: list[StoredRecipe], with_sources: bool) -> tuple[Record, ...]:
        selected = {recipe.record.ref for recipe in recipes if with_sources and recipe.has_source}
        sources = {str(ref): ref in selected for ref in self._recipes}
        requires = tuple(recipe.reference for recipe in recipes)
        installed = self._install_locked(requires, sources)
        self._check_install(installed, recipes)
        return tuple(
            recipe.installed(
                installed.package(recipe.record.ref),
                with_sources=with_sources and recipe.has_source,
            )
            for recipe in recipes
        )

    def _install_locked(
        self, requires: tuple[str, ...], sources: dict[str, bool]
    ) -> ResolvedConanGraph:
        if self._lockfile is not None:
            return ResolvedConanGraph(
                self._client.install(requires, sources, lockfile=self._lockfile)
            )
        with TemporaryDirectory(prefix="vectra-lock-") as directory:
            lockfile = Path(directory) / "conan.lock"
            self._client.save_lockfile(self.graph.native, lockfile)
            return ResolvedConanGraph(self._client.install(requires, sources, lockfile=lockfile))

    def _check_install(self, installed: ResolvedConanGraph, recipes: list[StoredRecipe]) -> None:
        references = set(installed.references)
        if installed.editable_references != self.graph.editable_references.intersection(references):
            raise Conflict("Workspace changed; resolve the project again")
        if not references.issubset(self.graph.references) or not all(
            recipe.reference in references for recipe in recipes
        ):
            raise Conflict("Installed dependencies differ from the resolved graph")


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
        self._recipe_file = recipe_file.expanduser().resolve() if recipe_file is not None else None
        if any(not isinstance(dep, Ref) for dep in dependencies):
            raise InvalidPackage("Dependencies must be Ref values")
        if self._recipe_file is None and any(
            dep.without_revision() == record.ref for dep in dependencies
        ):
            raise InvalidPackage("A package cannot depend on itself")
        self.dependencies = tuple(dependencies)

    @cached_property
    def graph(self) -> ResolvedConanGraph:
        update = (
            self.lockfile is None
            and self._client.remote is not None
            and any(dep.revision is None for dep in self.dependencies)
        )
        requires = () if self._recipe_file is not None else tuple(map(str, self.dependencies))
        return ResolvedConanGraph(
            self._client.graph(
                self._recipe_file, requires=requires, lockfile=self.lockfile, update=update
            )
        )

    @cached_property
    def resolved(self) -> PackageGraph:
        return PackageGraph(self._catalog, self.record, self.graph, lockfile=self.lockfile)

    def publish(self) -> Record:
        if self._recipe_file is None:
            raise InvalidPackage("Publishing requires a conanfile.py")
        record = self._publication_record()
        publication = Publication(self._recipe_file, record, tuple(map(str, self.dependencies)))
        with (
            publishing(publication),
            TemporaryDirectory(prefix="vectra-publish-") as temporary,
        ):
            output = Path(temporary)
            lockfile = self.lockfile
            if lockfile is None and self.dependencies:
                lockfile = output / "conan.lock"
                self._client.save_lockfile(self.resolved.graph.native, lockfile)
            return self._export(self._recipe_file, output, lockfile=lockfile)

    def _prepare(self, record: LocalRecord) -> LocalRecord:
        if not isinstance(record, LocalRecord):
            raise InvalidPackage("Expected one LocalRecord")
        if not isinstance(record.ref, Ref):
            raise InvalidPackage("This operation requires a Ref with an exact version")
        if record.ref.revision is not None:
            raise InvalidPackage("A local package root must not specify a revision")
        if record.source is not None:
            record.source = record.source.expanduser().absolute()
        for name, path in record._packaged_files.items():
            record.files[name] = path.expanduser().absolute()
        return record

    def _publication_record(self) -> LocalRecord:
        files: dict[str, Path] = {}
        for name, path in self.record._packaged_files.items():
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
        return replace(self.record, source=source, files={**self.record.files, **files})

    def _export(self, path: Path, output: Path, *, lockfile: Path | None) -> Record:
        native = self._client.export_package(path, lockfile=lockfile, output=output)
        reference = native.root.ref
        if reference is None:
            raise InvalidPackage("Conan did not return the exported recipe reference")
        pinned = reference.repr_notime()
        recipe = StoredRecipe(self._client.cache_path(pinned), reference=pinned)
        installed = recipe.installed(native.root.conanfile, with_sources=False)
        binary = native.root.pref.repr_notime()
        try:
            self._catalog._check_result_publication(installed.ref, self.record.primary_ref)
            if any(ref != binary for ref in self._client.binary_references(installed.ref)):
                raise Conflict(f"A different binary is already published for {installed.ref}")
        except Conflict:
            # Remove the rejected export so local installs still resolve the published binary.
            self._client.run("remove", binary, "--confirm")
            raise
        self._client.upload(binary)
        return installed

    @staticmethod
    def _local_path(path: Path) -> Path:
        try:
            return path.expanduser().resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise InvalidPackage(f"Publication input does not exist: {path}") from exc
