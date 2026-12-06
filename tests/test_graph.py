"""Each project description has its own resolver and lockfile scope."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.graph_helpers import Graph
from tests.helpers import local_record
from vectra._internal.publication import publish
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.records import Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_failed_lock_creation_preserves_previous_scope(catalog: Catalog, tmp_path: Path) -> None:
    parent = tmp_path / "directory"
    parent.mkdir()
    graph = Graph(
        catalog,
        local_record(Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))),
    )
    original = graph.create_lockfile(parent / "conan.lock")
    contents = original.read_bytes()
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    with pytest.raises(CatalogError):
        graph.create_lockfile(blocked)
    assert original.read_bytes() == contents


def test_lockfile_uses_the_resolved_snapshot_without_more_conan_commands(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc", "leaf", "rtl", "default", "1.0"))),
    )
    local = local_record(Record(Ref.from_fields("soc", "top", "rtl", "default", "1.0")))
    graph = Graph(catalog, local, dependencies=(dependency.ref,))
    records, topology = graph.records, graph.edges

    def reject(*_arguments: str) -> object:
        raise AssertionError("Saving a resolved graph must not issue more Conan commands")

    with monkeypatch.context() as patch:
        patch.setattr(catalog._client, "run", reject)
        lockfile = graph.create_lockfile(tmp_path / "conan.lock")
    assert graph.records == records and graph.edges is topology
    locked = Graph(catalog, local, dependencies=(dependency.ref,), lockfile=lockfile)
    assert locked.records == graph.records and locked.edges == graph.edges
