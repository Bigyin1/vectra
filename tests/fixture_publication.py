"""Conan commands for synthetic packages and registry fixtures."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]

from vectra._internal.conan import registry
from vectra._internal.conan.graph import host_nodes, validate_graph
from vectra._internal.conan.output import conan_output
from vectra._internal.conan.types import NativeGraph
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.recipe import StoredRecipe, read_node
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication.inputs import PackageInput, Publication, _prepare, publishing
from vectra._internal.publication.release import publish as publish_recipe


def _validate_inputs(catalog: Catalog, graph: NativeGraph) -> None:
    validate_graph(graph)
    for _, node in host_nodes(graph):
        read_node(node, catalog._client)


def save_lockfile(graph: NativeGraph, output: Path) -> None:
    """Save a native lock for a synthetic test consumer."""
    with conan_output():
        LockfileAPI.save_lockfile(LockfileAPI.update_lockfile(None, graph, clean=True), str(output))


def create_lockfile(catalog: Catalog, directory: Path) -> None:
    """Prepare native fixture locks, including graphs with unpublished editables."""
    client = catalog._client
    graph = client.graph(directory / "conanfile.py", update=client.remote is not None, dev=True)
    save_lockfile(graph, directory / "conan.lock")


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
) -> Record:
    """Create synthetic inputs. Seed models a package uploaded outside Vectra."""
    catalog._client.require_remote()
    if record.ref.revision is not None:
        raise InvalidPackage("A local package root must not specify a revision")
    if any(not isinstance(ref, Ref) for ref in dependencies):
        raise InvalidPackage("Dependencies must be Ref values")
    with TemporaryDirectory(prefix="vectra-test-publish-") as temp:
        output = Path(temp)
        if lockfile is None:
            publication = Publication(
                recipe_file.resolve(), _prepare(record), tuple(map(str, dependencies))
            )
            with publishing(publication):
                graph = catalog._client.graph(
                    recipe_file, update=catalog._client.remote is not None
                )
                _validate_inputs(catalog, graph)
                lockfile = output / "conan.lock"
                save_lockfile(graph, lockfile)
        if not seed:
            return publish_recipe(
                catalog._client, recipe_file, record, dependencies=dependencies, lockfile=lockfile
            )

        publication = Publication(
            recipe_file.resolve(), _prepare(record), tuple(map(str, dependencies))
        )
        client = catalog._client
        with publishing(publication):
            native = client.export_package(recipe_file, lockfile=lockfile, output=output)
        assert native.root.ref is not None
        ref = native.root.ref.repr_notime()
        stored = StoredRecipe(client.cache_path(ref), reference=ref)
        client.upload(native.root.pref.repr_notime())
        return stored.installed(native.root.conanfile)


def registry_refs(catalog: Catalog, pattern: str = "*/*#*") -> tuple[Ref, ...]:
    return tuple(sorted(Ref(ref) for ref in registry.list_packages(catalog._client, pattern)))
