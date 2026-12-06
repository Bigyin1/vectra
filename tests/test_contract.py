"""The public contract contains immutable records and exact dependencies."""

from __future__ import annotations

from typing import cast

import pytest

from tests.graph_helpers import Graph
from tests.helpers import local_record, release, resolve_published
from vectra._internal.publication import PackageInput, publish
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage, NotFound
from vectra.api.query import SearchQuery
from vectra.api.records import Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_get_returns_published_records_and_reports_missing(catalog: Catalog) -> None:
    first, second = release("first"), release("second")
    second = publish(catalog, FIXTURE_RECIPE, local_record(second))
    first = publish(catalog, FIXTURE_RECIPE, local_record(first))
    assert catalog.get(Ref.from_fields(**first.ref.to_dict())) == first
    assert catalog.get(Ref.from_fields(**second.ref.to_dict())) == second
    with pytest.raises(NotFound):
        catalog.get(Ref.from_fields(**release("absent").ref.to_dict()))
    assert catalog.search(SearchQuery()) == (first, second)


def test_new_revision_preserves_previously_published_records(catalog: Catalog) -> None:
    original = release("existing")
    original = publish(catalog, FIXTURE_RECIPE, local_record(original))
    changed = publish(
        catalog, FIXTURE_RECIPE, local_record(Record(original.ref, {"changed": True}))
    )
    assert changed.ref != original.ref
    assert catalog.search(SearchQuery()) == (changed,)
    assert catalog.get(Ref.from_fields(**original.ref.to_dict())) == original


@pytest.mark.parametrize("count", [0, 1, 2])
def test_publish_rejects_record_collections(catalog: Catalog, count: int) -> None:
    records = tuple(release(f"record-{index}") for index in range(count))
    with pytest.raises(InvalidPackage, match="requires a PackageInput"):
        publish(catalog, FIXTURE_RECIPE, cast(PackageInput, records))
    assert not catalog.search(SearchQuery())


@pytest.mark.parametrize("problem", ["duplicate", "missing", "self", "edge-value"])
def test_invalid_dependencies_do_not_publish(catalog: Catalog, problem: str) -> None:
    source, target = release("source"), release("target")
    target = publish(catalog, FIXTURE_RECIPE, local_record(target))
    dependencies: tuple[Ref, ...] = (target.ref,)
    exception: type[Exception] = InvalidPackage
    if problem == "duplicate":
        dependencies = (target.ref, target.ref)
    elif problem == "missing":
        dependencies = (release("missing").ref,)
        exception = NotFound
    elif problem == "self":
        dependencies = (source.ref,)
    else:
        dependencies = (cast(Ref, (source.ref, target.ref)),)
    with pytest.raises(exception):
        source = publish(catalog, FIXTURE_RECIPE, local_record(source), dependencies=dependencies)
    assert catalog.search(SearchQuery()) == (target,)


def test_dependencies_must_already_exist(catalog: Catalog) -> None:
    first, second = release("first"), release("second")
    with pytest.raises(NotFound):
        first = publish(catalog, FIXTURE_RECIPE, local_record(first), dependencies=(second.ref,))
    second = publish(catalog, FIXTURE_RECIPE, local_record(second))
    first = publish(catalog, FIXTURE_RECIPE, local_record(first), dependencies=(second.ref,))
    with pytest.raises(InvalidPackage, match="contains a cycle"):
        publish(catalog, FIXTURE_RECIPE, local_record(second), dependencies=(first.ref,))
    assert tuple(sorted(resolve_published(catalog, first.ref).edges)) == ((first.ref, second.ref),)


def test_diamond_has_one_record_per_ref_and_exact_edges(catalog: Catalog) -> None:
    root, left, right, shared = (release(name) for name in ("root", "left", "right", "shared"))
    shared = publish(catalog, FIXTURE_RECIPE, local_record(shared))
    left = publish(catalog, FIXTURE_RECIPE, local_record(left), dependencies=(shared.ref,))
    right = publish(catalog, FIXTURE_RECIPE, local_record(right), dependencies=(shared.ref,))
    root = publish(catalog, FIXTURE_RECIPE, local_record(root), dependencies=(left.ref, right.ref))
    edges = (
        (root.ref, left.ref),
        (root.ref, right.ref),
        (left.ref, shared.ref),
        (right.ref, shared.ref),
    )
    graph = resolve_published(catalog, root.ref)
    assert {record.ref for record in graph.records} == {
        root.ref,
        left.ref,
        right.ref,
        shared.ref,
    }
    assert tuple(sorted(graph.edges)) == tuple(sorted(edges))
    assert Graph(catalog, Ref.from_fields(**root.ref.to_dict())).dependencies() == (
        left,
        right,
    )
    assert resolve_published(catalog, shared.ref).records == (shared,)


def test_missing_graph_roots_are_errors(catalog: Catalog) -> None:
    ref = release("missing").ref
    with pytest.raises(NotFound):
        Graph(catalog, Ref.from_fields(**ref.to_dict())).dependencies()
