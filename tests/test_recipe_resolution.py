"""Recipe resolution reuses Conan's cache and filters before reading metadata."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import export_recipe, publish
from tests.graph_helpers import Graph
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.records import Record, Ref
from vectra.testing import LocalServer


@pytest.fixture
def tree(catalog: Catalog) -> tuple[Record, Record, Record]:
    left = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.left.rtl.default/1.0")))
    right = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("soc.right.rtl.default/1.0")))
    root = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.root.rtl.default/1.0")),
        dependencies=(left.ref, right.ref),
    )
    return left, right, root


def test_cached_exact_tree_needs_no_network(
    catalog: Catalog, tree: tuple[Record, Record, Record]
) -> None:
    left, right, root = tree
    with patch("requests.sessions.Session.send", side_effect=AssertionError("Unexpected HTTP")):
        assert catalog.info(root.ref) == root
        assert catalog.get(root.ref) == root
        assert Graph(catalog, root.ref).dependencies() == (left, right)
        graph = Graph(catalog, root.ref)
        assert graph.records == tuple(sorted(tree, key=lambda record: record.ref))
        assert graph.get((root.ref, left.ref)) == (root, left)
        local = PackageInput(Ref("soc.consumer.rtl.default/1.0"))
        assert Graph(catalog, local, dependencies=(root.ref,)).requirements == (root.ref,)


@pytest.mark.parametrize("published", [False, True])
def test_fresh_graph_reads_recipes_from_native_paths(
    conan_server: LocalServer,
    tmp_path: Path,
    tree: tuple[Record, Record, Record],
    *,
    published: bool,
) -> None:
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    ref = Ref(str(tree[-1].ref))
    local = PackageInput(Ref("soc.consumer.rtl.default/1.0"))
    with (
        patch.object(reader._client, "run", wraps=reader._client.run) as commands,
        patch.object(reader._client, "download_recipe", side_effect=AssertionError("Reload")),
    ):
        graph = Graph(reader, ref) if published else Graph(reader, local, dependencies=(ref,))
        assert all(record in graph.records for record in tree)
        assert commands.call_count == 1
        assert commands.call_args.args[:2] == ("graph", "info")
        assert "--update" not in commands.call_args.args
        assert graph.get(tuple(record.ref for record in tree)) == tree
        assert commands.call_count == 1


def test_unpinned_graph_resolves_before_metadata_reads(
    conan_server: LocalServer,
    tmp_path: Path,
    tree: tuple[Record, Record, Record],
) -> None:
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    ref = Ref(str(tree[-1].ref.without_revision()))
    local = PackageInput(Ref("soc.consumer.rtl.default/1.0"))
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        graph = Graph(reader, local, dependencies=(ref,))
        assert commands.call_count == 1
        assert commands.call_args.args[:2] == ("graph", "info")
        assert "--update" in commands.call_args.args
    assert graph.requirements == (tree[-1].ref,)
    lock = graph.create_lockfile(tmp_path / "project.lock")
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        assert Graph(reader, local, dependencies=(ref,), lockfile=lock).records == graph.records
        assert commands.call_count == 1
        assert "--update" not in commands.call_args.args


def _external_recipe(directory: Path, ref: Ref, dependency: Ref) -> None:
    directory.mkdir()
    (directory / "conanfile.py").write_text(
        "from conan import ConanFile\nclass Native(ConanFile):\n"
        f"    name = {ref.package_name!r}\n    version = {ref.version!r}\n"
        f"    requires = '{dependency}'\n"
    )


def test_floating_requirements_use_latest_revision(catalog: Catalog, tmp_path: Path) -> None:
    ref = Ref("soc.leaf.rtl.default/1.0")
    publish(catalog, FIXTURE_RECIPE, PackageInput(ref, {"generation": 1}))
    root = PackageInput(Ref("soc.external.rtl.default/1.0"))
    _external_recipe(tmp_path / "recipe", root.ref, ref)
    catalog._client.upload(export_recipe(catalog, tmp_path / "recipe"))
    second = publish(
        catalog, FIXTURE_RECIPE, PackageInput(ref, {"generation": 2}, tags=("v2",)), seed=True
    )
    assert Graph(catalog, root.ref).dependencies() == (second,)


def test_cache_errors_do_not_trigger_remote_fallback(catalog: Catalog) -> None:
    with (
        patch.object(catalog._client, "cache_path", side_effect=CatalogError("Unreadable cache")),
        patch.object(catalog._client, "run", side_effect=AssertionError("Unexpected download")),
        pytest.raises(CatalogError, match="Unreadable cache"),
    ):
        catalog._client.download_recipe("soc.root.rtl.default/1.0#" + "a" * 32)


def test_pinned_external_recipe_refreshes_floating_dependencies(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    logical = Ref("soc.leaf.rtl.default/1.0")
    first = publish(catalog, FIXTURE_RECIPE, PackageInput(logical, {"generation": 1}))
    external = PackageInput(Ref("soc.external.rtl.default/1.0"))
    _external_recipe(tmp_path / "recipe", external.ref, logical)
    pinned = export_recipe(catalog, tmp_path / "recipe")
    catalog._client.upload(pinned)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    ref = Ref(pinned)
    lock = Graph(reader, ref).create_lockfile(tmp_path / "external.lock")
    second = publish(
        catalog, FIXTURE_RECIPE, PackageInput(logical, {"generation": 2}, tags=("v2",)), seed=True
    )
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        assert Graph(reader, ref).requirements == (second.ref,)
        calls = [call.args for call in commands.call_args_list]
        assert len(calls) == 2
        assert all(args[:2] == ("graph", "info") for args in calls)
        assert "--update" not in calls[0] and "--update" in calls[1]
    assert Graph(reader, ref, lockfile=lock).requirements == (first.ref,)
    local = PackageInput(Ref("soc.consumer.rtl.default/1.0"))
    assert second in Graph(reader, local, dependencies=(ref,)).records
