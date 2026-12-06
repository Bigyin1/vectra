"""Conan commands for synthetic packages and registry fixtures."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from vectra._internal.dependency_graph import _graph_recipes
from vectra._internal.graph import ResolvedConanGraph
from vectra._internal.publication import PackageInput, Publication, _prepare, publishing
from vectra._internal.publication import publish as publish_recipe
from vectra._internal.recipe import StoredRecipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref


def create_lockfile(catalog: Catalog, directory: Path) -> None:
    client = catalog._client
    client.run(
        "lock",
        "create",
        str(directory / "conanfile.py"),
        "--lockfile",
        "",
        *(("--update",) if client.remote else ()),
        "--lockfile-out",
        str(directory / "conan.lock"),
        *client.source_args,
    )


def export_recipe(catalog: Catalog, directory: Path) -> str:
    from vectra._internal.types import NativeReference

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
                _graph_recipes(ResolvedConanGraph(graph))
                lockfile = output / "conan.lock"
                catalog._client.save_lockfile(graph, lockfile)
        if not seed:
            return publish_recipe(
                catalog, recipe_file, record, dependencies=dependencies, lockfile=lockfile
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
        return stored.installed(native.root.conanfile, with_sources=False)


def registry_refs(catalog: Catalog, pattern: str = "*/*#*") -> tuple[Ref, ...]:
    return tuple(sorted(Ref(ref) for ref in catalog._client.list_packages(pattern)))
