"""Conan commands for synthetic packages and registry fixtures."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from vectra._internal.conan import lockfile as locks
from vectra._internal.conan import registry
from vectra._internal.conan.graph import ResolvedConanGraph
from vectra._internal.conan.metadata import Documents
from vectra._internal.packages.graph import _graph_recipes
from vectra._internal.packages.history import History
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.publication.preparation import (
    PackageInput,
    Publication,
    ReleaseInputs,
    publishing,
)
from vectra._internal.publication.release import publish as publish_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref


def create_lockfile(catalog: Catalog, directory: Path) -> None:
    """Prepare native fixture locks, including graphs with unpublished editables."""
    client = catalog._client
    graph = client.graph(directory / "conanfile.py", update=client.remote is not None)
    locks.save_lockfile(graph, directory / "conan.lock")


def export_recipe(catalog: Catalog, directory: Path) -> str:
    from vectra._internal.conan.types import NativeReference

    result = cast(
        dict[str, NativeReference], catalog._client.run("export", str(directory), "--no-remote")
    )
    return result["reference"].repr_notime()


def publish(  # noqa: PLR0913 - explicit test fixture inputs
    catalog: Catalog,
    recipe_file: Path,
    record: PackageInput,
    *,
    dependencies: tuple[Ref, ...] = (),
    lockfile: Path | None = None,
    seed: bool = False,
    history: History | None = None,
) -> Record:
    """Create synthetic inputs. Seed models a package uploaded outside Vectra."""
    catalog._client.require_remote()
    if record.ref.revision is not None:
        raise InvalidPackage("A local package root must not specify a revision")
    if any(not isinstance(ref, Ref) for ref in dependencies):
        raise InvalidPackage("Dependencies must be Ref values")
    with TemporaryDirectory(prefix="vectra-test-publish-") as temp:
        output = Path(temp)
        publication = Publication.prepare(
            recipe_file, record, ReleaseInputs(dependencies, history or History())
        )
        if lockfile is None:
            with publishing(publication):
                graph = catalog._client.graph(
                    recipe_file, update=catalog._client.remote is not None
                )
                _graph_recipes(ResolvedConanGraph(graph), catalog._client)
                lockfile = output / "conan.lock"
                locks.save_lockfile(graph, lockfile)
        if not seed:
            return publish_recipe(catalog, publication, lockfile=lockfile)

        client = catalog._client
        with publishing(publication):
            native = client.export_package(recipe_file, lockfile=lockfile, output=output)
        assert native.root.ref is not None
        ref = native.root.ref.repr_notime()
        docs = Documents(result=publication.result, history=publication.inputs.history)
        stored = StoredRecipe(client.cache_path(ref), reference=ref, documents=docs)
        client.upload(native.root.pref.repr_notime())
        return stored.installed(native.root.conanfile, with_sources=False)


def registry_refs(catalog: Catalog, pattern: str = "*/*#*") -> tuple[Ref, ...]:
    return tuple(sorted(Ref(ref) for ref in registry.list_recipes(catalog._client, pattern)))
