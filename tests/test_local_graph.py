"""Resolve unpublished consumers using the native Conan graph API."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from tests.graph_helpers import Graph
from tests.helpers import local_record
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage, NotFound
from vectra.api.records import Record, Ref


@pytest.fixture
def local_catalog(catalog: Catalog) -> Catalog:
    return catalog


def record(name: str, version: str = "1.0") -> Record:
    return Record(Ref.from_fields(f"soc.{name}.rtl.default", version))


def test_unpublished_consumer_resolves_shared_dependencies(local_catalog: Catalog) -> None:
    catalog = local_catalog
    leaf, left, right = (record(name) for name in ("leaf", "left", "right"))
    leaf = publish(catalog, FIXTURE_RECIPE, local_record(leaf))
    left, right = (
        publish(catalog, FIXTURE_RECIPE, local_record(branch), dependencies=(leaf.ref,))
        for branch in (left, right)
    )
    root = Record(record("top").ref, {"local": ["working-tree"]})
    graph = Graph(local_catalog, local_record(root), dependencies=(left.ref, right.ref))
    assert {item.ref for item in graph.records} == {leaf.ref, left.ref, right.ref}
    assert set(graph.edges) == {
        (root.ref, left.ref),
        (root.ref, right.ref),
        (left.ref, leaf.ref),
        (right.ref, leaf.ref),
    }
    left_view = graph.for_package(left.ref)
    assert left_view.topological_refs == (leaf.ref, left.ref)
    assert left_view.info(leaf.ref) is graph.info(leaf.ref)
    host = graph._resolved.native.root.conanfile.dependencies.host
    native_order = tuple(Ref(item.ref.repr_notime()) for item in host.topological_sort.values())
    assert tuple(record.ref for record in graph.get()) == native_order
    assert graph.root_ref == root.ref
    with pytest.raises(NotFound):
        catalog.get(Ref.from_fields(**root.ref.to_dict()))
    assert len(registry_refs(catalog)) == 3


def test_local_consumer_with_no_dependencies(local_catalog: Catalog) -> None:
    root = record("top")
    graph = Graph(local_catalog, local_record(root))
    assert graph.records == ()
    assert tuple(sorted(graph.edges)) == ()
    assert registry_refs(local_catalog) == ()


def test_local_data_overrides_published_root(local_catalog: Catalog) -> None:
    catalog = local_catalog
    old, current, root = (record(name) for name in ("old", "current", "top"))
    old = publish(catalog, FIXTURE_RECIPE, local_record(old))
    current = publish(catalog, FIXTURE_RECIPE, local_record(current))
    root = publish(catalog, FIXTURE_RECIPE, local_record(root), dependencies=(old.ref,))
    local = Record(root.ref, {"local": True})
    graph = Graph(catalog, local_record(local), dependencies=(current.ref,))
    assert graph.records == (current,)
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
        publish(catalog, FIXTURE_RECIPE, local_record(item))
    left = publish(catalog, FIXTURE_RECIPE, local_record(left), dependencies=(first.ref,))
    right = publish(catalog, FIXTURE_RECIPE, local_record(right), dependencies=(second.ref,))
    with pytest.raises(Conflict):
        Graph(local_catalog, local_record(root), dependencies=(left.ref, right.ref))


def test_local_graph_rejects_cycles_and_missing_dependencies(local_catalog: Catalog) -> None:
    catalog = local_catalog
    root, child = record("top"), record("child")
    with pytest.raises(InvalidPackage):
        Graph(catalog, local_record(root), dependencies=(root.ref,))
    with pytest.raises(NotFound):
        Graph(catalog, local_record(root), dependencies=(child.ref,))
    root = publish(catalog, FIXTURE_RECIPE, local_record(root))
    child = publish(catalog, FIXTURE_RECIPE, local_record(child), dependencies=(root.ref,))
    with pytest.raises(InvalidPackage):
        Graph(catalog, local_record(root), dependencies=(child.ref,))


def test_conan_resolves_one_consumer_without_exporting(
    monkeypatch: pytest.MonkeyPatch, *, catalog: Catalog
) -> None:
    connection = Catalog(catalog._client.home)
    catalog = connection
    dependencies = tuple(record(name) for name in ("left", "right"))
    for item in dependencies:
        publish(catalog, FIXTURE_RECIPE, local_record(item))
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
    leaf = publish(catalog, FIXTURE_RECIPE, local_record(leaf))
    child = publish(catalog, FIXTURE_RECIPE, local_record(child), dependencies=(leaf.ref,))
    lockfile = Graph(catalog, local_record(root), dependencies=(child.ref,)).create_lockfile(
        tmp_path / "project/conan.lock"
    )
    original = lockfile.read_bytes()
    expected = Graph(catalog, local_record(root), dependencies=(child.ref,))
    locked = Graph(catalog, local_record(root), dependencies=(child.ref,), lockfile=lockfile)
    assert locked.records == expected.records and locked.edges == expected.edges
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
