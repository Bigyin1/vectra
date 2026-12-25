"""Published roots expose the same fixed graph and batch retrieval as local projects."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from vectra._internal.errors import InvalidPackage, NotFound
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput
from vectra.testing import LocalServer


def test_published_graph_has_an_exact_root_without_a_consumer_node(catalog: Catalog) -> None:
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.leaf.rtl/1.0"), pkg_types=("fixture",)),
    )
    root = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",)),
        dependencies=(leaf.ref,),
    )
    graph = Graph(catalog, root.ref.without_revision())
    assert graph.record == root
    assert type(graph.record) is Record
    assert graph.requirements == (leaf.ref,)
    assert tuple(sorted(graph.edges)) == ((root.ref, leaf.ref),)
    assert graph.records == (leaf, root)
    assert [dep.record for dep in graph.inputs] == [leaf]
    with pytest.raises(InvalidPackage, match="requirements come from"):
        Graph(catalog, root.ref, dependencies=(leaf.ref,))
    with pytest.raises(NotFound):
        Graph(catalog, Ref("soc.missing.rtl/1.0"))


def test_published_tree_installs_root_and_dependencies_in_one_batch(
    catalog: Catalog, checkout: Path, tmp_path: Path, conan_server: LocalServer
) -> None:
    artifact = tmp_path / "report"
    artifact.write_text("data")
    leaf = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.leaf.rtl/1.0"),
            source=checkout,
            files={"report": artifact},
            pkg_types=("fixture",),
        ),
    )
    root = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.top.rtl/1.0"),
            source=checkout,
            files={"report": artifact},
            pkg_types=("fixture",),
        ),
        dependencies=(leaf.ref,),
    )
    reader = Catalog(conan_server.configure(tmp_path / "reader", local_sources=True))
    requested = Ref.from_fields(**root.ref.to_dict())
    with (
        patch.object(reader._client, "download_recipe", wraps=reader._client.download_recipe) as dl,
        patch.object(reader._client, "run", wraps=reader._client.run) as run,
    ):
        graph = Graph(reader, requested, install=True)
        assert [call.args[0] for call in run.call_args_list] == ["install"]
        records = graph.records
        assert tuple(record.ref for record in records) == (leaf.ref, root.ref)
        assert all(record.files["report"].read_text() == "data" for record in records)
        assert all(record.source and (record.source / "cpu.sv").is_file() for record in records)
        assert graph.record is records[1]
        assert dl.call_count == 0
        assert sum(call.args[0] == "install" for call in run.call_args_list) == 1


def test_published_graph_and_lock_keep_the_root_revision(catalog: Catalog, tmp_path: Path) -> None:
    artifact = tmp_path / "report"
    artifact.write_text("first")
    local = PackageInput(Ref("soc.top.rtl/1.0"), files={"report": artifact}, pkg_types=("fixture",))
    first = publish(catalog, FIXTURE_RECIPE, local)
    graph = Graph(catalog, first.ref.without_revision())
    lock = graph.create_lockfile(tmp_path / "stored.lock")
    artifact.write_text("second")
    local.payload = {"generation": 2}
    second = publish(catalog, FIXTURE_RECIPE, local, seed=True)
    assert second.ref != first.ref
    assert Graph(catalog, first.ref.without_revision()).record.ref == second.ref
    assert Graph(catalog, first.ref.without_revision(), lockfile=lock).record.ref == first.ref
    installed = Graph(catalog, first.ref.without_revision(), lockfile=lock, install=True)
    assert installed.record.files["report"].read_text() == "first"
    with pytest.raises(InvalidPackage, match="Revision is not part"):
        graph.info(second.ref)
    with pytest.raises(InvalidPackage):
        Graph(catalog, second.ref, lockfile=lock)


def test_recipe_changes_preserve_published_recipe_readability(
    catalog: Catalog, tmp_path: Path
) -> None:
    local = PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",))
    first = publish(catalog, FIXTURE_RECIPE, local)
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(FIXTURE_RECIPE.read_text() + "\n# Recipe documentation changed.\n")
    second = publish(catalog, recipe, local, seed=True)
    assert first.ref != second.ref
    assert catalog.published_recipe(first.ref).record == first
    assert Graph(catalog, first.ref).records == (first,)
    assert catalog.get(first.ref) == first
    assert catalog.get(second.ref) == second
