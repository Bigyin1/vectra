"""Each project description has its own resolver and lockfile scope."""

from __future__ import annotations

from pathlib import Path

import pytest

from coreref._internal.dependency_graph import Graph
from coreref.api.catalog import Catalog
from coreref.api.errors import CatalogError, InvalidPackage
from coreref.api.query import SearchQuery
from coreref.api.records import LocalRecord, Record, Ref
from tests.helpers import local_record


def test_graphs_with_separate_inputs_and_locks_share_a_workspace(
    catalog: Catalog, tmp_path: Path
) -> None:
    first = catalog.publish(
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0")))
    )
    second = catalog.publish(
        local_record(Record(Ref.from_fields(**(first.ref.to_dict() | {"version": "2.0"}))))
    )
    root = Record(Ref.from_fields("soc", "top", "rtl", "default", "1.0"))
    left = Graph(catalog, local_record(root), dependencies=(first.ref,))
    right = Graph(
        catalog,
        local_record(
            Record(
                Ref.from_fields(**(root.ref.to_dict() | {"component": "other"})),
                root.payload,
            )
        ),
        dependencies=(second.ref,),
    )
    left_path = left.create_lockfile(tmp_path / "left.lock")
    left_lock = left_path.read_bytes()
    right_path = right.create_lockfile(tmp_path / "right.lock")
    assert left_path != right_path
    assert left.lockfile == left_path
    assert right.lockfile == right_path
    assert {record.ref for record in left.records} == {root.ref, first.ref}
    assert {record.ref for record in right.records} == {right.record.ref, second.ref}
    right.create_lockfile()
    assert left_path.read_bytes() == left_lock
    assert catalog.search(SearchQuery()) == (first, second)


def test_graph_lockfile_requires_a_path(catalog: Catalog) -> None:
    graph = Graph(
        catalog,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))),
    )
    with pytest.raises(CatalogError, match="lockfile path"):
        graph.create_lockfile()


def test_failed_lock_creation_preserves_previous_scope(catalog: Catalog, tmp_path: Path) -> None:
    parent = tmp_path / "directory"
    parent.mkdir()
    graph = Graph(
        catalog,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))),
    )
    original = graph.create_lockfile(parent / "conan.lock")
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    with pytest.raises(CatalogError):
        graph.create_lockfile(blocked)
    assert graph.lockfile == original


def test_legacy_coordinate_names_are_rejected() -> None:
    from coreref._internal.references import from_conan_reference

    with pytest.raises(InvalidPackage):
        from_conan_reference("soc.cpu.rtl/1.0")


def test_lockfile_uses_the_resolved_snapshot_without_more_conan_commands(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependency = catalog.publish(
        local_record(Record(Ref.from_fields("soc", "leaf", "rtl", "default", "1.0")))
    )
    local = local_record(Record(Ref.from_fields("soc", "top", "rtl", "default", "1.0")))
    graph = Graph(catalog, local, dependencies=(dependency.ref,))
    records, topology = graph.records, graph.networkx

    def reject(*_arguments: str) -> object:
        raise AssertionError("Saving a resolved graph must not issue more Conan commands")

    with monkeypatch.context() as patch:
        patch.setattr(catalog._client, "run", reject)
        lockfile = graph.create_lockfile(tmp_path / "conan.lock")
        assert graph.create_lockfile() == lockfile
    assert graph.records == records and graph.networkx is topology
    assert Graph(catalog, local, dependencies=(dependency.ref,), lockfile=lockfile) == graph


@pytest.mark.parametrize(
    "attribute",
    [
        "catalog",
        "record",
        "records",
        "requirements",
        "networkx",
        "lockfile",
    ],
)
def test_resolved_structure_cannot_be_reassigned(catalog: Catalog, attribute: str) -> None:
    local = LocalRecord(Ref.from_fields("soc", "top", "rtl", "default", "1.0"))
    graph = Graph(catalog, local)
    expected = graph.ordered_refs(local.ref)
    with pytest.raises(AttributeError):
        setattr(graph, attribute, None)
    assert graph.ordered_refs(local.ref) is expected
    assert graph.record == local


def test_local_views_share_one_working_record_and_preserve_resolved_coordinates(
    catalog: Catalog,
) -> None:
    local = LocalRecord(Ref("soc.top.rtl.default/1.0"))
    graph = Graph(catalog, local)
    expected = graph.ordered_refs(local.ref)
    views = (
        graph.record,
        graph.records[0],
        graph.ordered_records(local.ref)[0],
        graph.info(local.ref),
    )
    assert all(record is local for record in views)
    local.payload = {"changed": True}
    assert graph.record.payload == {"changed": True}
    assert graph.ordered_refs(local.ref) is expected
    assert graph.networkx is graph.networkx
    local.ref = Ref("soc.other.rtl.default/1.0")
    with pytest.raises(InvalidPackage, match="coordinates changed"):
        graph._publish()
