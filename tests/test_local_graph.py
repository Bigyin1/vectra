"""Resolve unpublished consumers using the native Conan graph API."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers import local_record
from vectra._internal.dependency_graph import Graph
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage, NotFound
from vectra.api.query import SearchQuery
from vectra.api.records import Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


@pytest.fixture
def local_catalog(catalog: Catalog) -> Catalog:
    return catalog


def record(name: str, version: str = "1.0") -> Record:
    return Record(Ref.from_fields("soc", name, "rtl", "default", version))


def test_unpublished_consumer_resolves_shared_dependencies(local_catalog: Catalog) -> None:
    catalog = local_catalog
    leaf, left, right = (record(name) for name in ("leaf", "left", "right"))
    leaf = catalog.publish(FIXTURE_RECIPE, local_record(leaf))
    left, right = (
        catalog.publish(FIXTURE_RECIPE, local_record(branch), dependencies=(leaf.ref,))
        for branch in (left, right)
    )
    root = Record(record("top").ref, {"local": ["working-tree"]})
    graph = Graph(local_catalog, local_record(root), dependencies=(left.ref, right.ref))
    assert {item.ref for item in graph.records} == {root.ref, leaf.ref, left.ref, right.ref}
    assert set(graph.edges) == {
        (root.ref, left.ref),
        (root.ref, right.ref),
        (left.ref, leaf.ref),
        (right.ref, leaf.ref),
    }
    native_order = tuple(map(Ref, graph._package.graph.references))
    assert graph.ordered_refs(root.ref) == (*native_order, root.ref)
    assert graph.ordered_refs(root.ref, stop_at=(left.ref,)) == (*native_order, root.ref)
    assert graph.ordered_refs(root.ref, stop_at=(left.ref, right.ref)) == (
        *(ref for ref in native_order if ref != leaf.ref),
        root.ref,
    )
    with pytest.raises(InvalidPackage, match="unreachable"):
        graph.ordered_refs(left.ref, stop_at=(right.ref,))
    stored_root = next(item for item in graph.records if item.ref == root.ref)
    assert stored_root.payload == {"local": ("working-tree",)}
    with pytest.raises(NotFound):
        catalog.get(Ref.from_fields(**root.ref.to_dict()))
    assert len(catalog.search(SearchQuery())) == 3


def test_local_consumer_with_no_dependencies(local_catalog: Catalog) -> None:
    root = record("top")
    graph = Graph(local_catalog, local_record(root))
    assert graph.records == (local_record(root),)
    assert tuple(sorted(graph.edges)) == ()
    assert local_catalog.search(SearchQuery()) == ()


def test_local_data_overrides_published_root(local_catalog: Catalog) -> None:
    catalog = local_catalog
    old, current, root = (record(name) for name in ("old", "current", "top"))
    old = catalog.publish(FIXTURE_RECIPE, local_record(old))
    current = catalog.publish(FIXTURE_RECIPE, local_record(current))
    root = catalog.publish(FIXTURE_RECIPE, local_record(root), dependencies=(old.ref,))
    local = Record(root.ref, {"local": True})
    graph = Graph(catalog, local_record(local), dependencies=(current.ref,))
    assert graph.records == (current, local_record(local))
    assert tuple(sorted(graph.edges)) == ((root.ref.without_revision(), current.ref),)
    assert catalog.get(Ref.from_fields(**root.ref.to_dict())) == root
    assert Graph(catalog, Ref.from_fields(**root.ref.to_dict())).dependencies() == (old,)


def test_local_graph_checks_versions_across_branches(local_catalog: Catalog) -> None:
    catalog = local_catalog
    first, second = (
        record("leaf"),
        record("leaf", "2.0"),
    )
    left, right, root = (record(name) for name in ("left", "right", "top"))
    for item in (first, second):
        catalog.publish(FIXTURE_RECIPE, local_record(item))
    left = catalog.publish(FIXTURE_RECIPE, local_record(left), dependencies=(first.ref,))
    right = catalog.publish(FIXTURE_RECIPE, local_record(right), dependencies=(second.ref,))
    with pytest.raises(Conflict):
        Graph(local_catalog, local_record(root), dependencies=(left.ref, right.ref))


def test_local_graph_rejects_cycles_and_missing_dependencies(local_catalog: Catalog) -> None:
    catalog = local_catalog
    root, child = record("top"), record("child")
    with pytest.raises(InvalidPackage):
        Graph(catalog, local_record(root), dependencies=(root.ref,))
    with pytest.raises(NotFound):
        Graph(catalog, local_record(root), dependencies=(child.ref,))
    root = catalog.publish(FIXTURE_RECIPE, local_record(root))
    child = catalog.publish(FIXTURE_RECIPE, local_record(child), dependencies=(root.ref,))
    with pytest.raises(InvalidPackage):
        Graph(catalog, local_record(root), dependencies=(child.ref,))


def test_conan_resolves_one_consumer_without_exporting(
    monkeypatch: pytest.MonkeyPatch, *, catalog: Catalog
) -> None:
    connection = Catalog(catalog._client.home)
    catalog = connection
    dependencies = tuple(record(name) for name in ("left", "right"))
    for item in dependencies:
        catalog.publish(FIXTURE_RECIPE, local_record(item))
    operations: list[tuple[str, ...]] = []
    original_run = connection._client.run

    def track(*arguments: str) -> object:
        operations.append(arguments)
        return original_run(*arguments)

    monkeypatch.setattr(connection._client, "run", track)
    Graph(
        catalog,
        local_record(record("top")),
        dependencies=tuple(d.ref for d in dependencies),
    )
    graphs = [args for args in operations if args[:2] == ("graph", "info")]
    assert len(graphs) == 1
    assert graphs[0].count("--requires") == 2
    assert all(str(item.ref) in graphs[0] for item in dependencies)
    assert not {args[0] for args in operations} & {"export", "export-pkg", "upload"}
    with pytest.raises(NotFound):
        catalog.get(Ref.from_fields(**record("top").ref.to_dict()))


def test_conan_local_consumer_uses_opaque_project_lockfile(
    tmp_path: Path, *, catalog: Catalog
) -> None:
    connection = Catalog(catalog._client.home)
    catalog = connection
    leaf, child, root = (record(name) for name in ("leaf", "child", "top"))
    leaf = catalog.publish(FIXTURE_RECIPE, local_record(leaf))
    child = catalog.publish(FIXTURE_RECIPE, local_record(child), dependencies=(leaf.ref,))
    lockfile = Graph(catalog, local_record(root), dependencies=(child.ref,)).create_lockfile(
        tmp_path / "project/conan.lock"
    )
    original = lockfile.read_bytes()
    expected = Graph(catalog, local_record(root), dependencies=(child.ref,))
    assert (
        Graph(catalog, local_record(root), dependencies=(child.ref,), lockfile=lockfile) == expected
    )
    assert lockfile.read_bytes() == original
    connection._client.run(
        "lock",
        "remove",
        "--requires=soc.leaf.rtl.default/*",
        "--lockfile",
        str(lockfile),
        "--lockfile-out",
        str(lockfile),
    )
    incomplete = lockfile.read_bytes()
    with pytest.raises(InvalidPackage, match="absent from its lockfile"):
        Graph(catalog, local_record(root), dependencies=(child.ref,), lockfile=lockfile)
    assert lockfile.read_bytes() == incomplete
