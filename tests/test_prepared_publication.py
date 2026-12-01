"""Prepared publication uses the captured graph while exporting declared requirements."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from coreref._internal.dependency_graph import Graph
from coreref._internal.types import NativeGraph
from coreref.api.catalog import Catalog
from coreref.api.errors import CatalogError, InvalidPackage
from coreref.api.records import LocalRecord, Ref


class Payload:
    def __init__(self) -> None:
        self.calls = 0
        self.text = "captured"

    def to_json(self) -> str:
        self.calls += 1
        return '{"value": "' + self.text + '"}'


def test_publish_graph_uses_updated_metadata_and_files_with_its_fixed_revision_choice(
    catalog: Catalog, tmp_path: Path
) -> None:
    dependency = Ref.from_fields("soc", "leaf", "rtl", "default", "1.0")
    first = catalog.publish(LocalRecord(dependency, {"generation": 1}))
    artifact = tmp_path / "result.lib"
    artifact.write_text("first file")
    payload = Payload()
    local = LocalRecord(
        Ref.from_fields("soc", "macro", "be", "lib-lef", "2.0"),
        payload,
        files={"lib": artifact},
    )
    graph = Graph(catalog, local, dependencies=(dependency,))
    local.files["new"] = tmp_path / "new.lib"
    local.files["new"].write_text("new result")
    artifact.write_text("updated file")
    payload.text = "edited"
    second = catalog.publish(LocalRecord(dependency, {"generation": 2}))
    with patch.object(catalog._client, "run", wraps=catalog._client.run) as commands:
        published = graph._publish()
    assert published.payload == {"value": "edited"} and payload.calls == 1
    assert published.files["lib"].read_text() == "updated file"
    assert published.files["new"].read_text() == "new result"
    assert graph.requirements == (first.ref,)
    assert Graph(catalog, published.ref).dependencies() == (second,)
    assert not any(call.args[:2] == ("graph", "info") for call in commands.call_args_list)
    assert sum(call.args[0] == "export-pkg" for call in commands.call_args_list) == 1
    assert graph._publish().ref == published.ref


def test_publish_resolved_graph_uses_captured_lock_after_original_is_deleted(
    catalog: Catalog, tmp_path: Path
) -> None:
    ref = Ref.from_fields("soc", "leaf", "rtl", "default", "1.0")
    first = catalog.publish(LocalRecord(ref, {"generation": 1}))
    root = LocalRecord(Ref.from_fields("soc", "parent", "rtl", "default", "1.0"))
    lock = Graph(catalog, root, dependencies=(ref,)).create_lockfile(tmp_path / "project.lock")
    second = catalog.publish(LocalRecord(ref, {"generation": 2}))
    prepared = Graph(catalog, root, dependencies=(ref,), lockfile=lock)
    lock.unlink()
    export = catalog._client.export_package

    def check_export(directory: Path, *, lockfile: Path | None) -> NativeGraph:
        native = export(directory, lockfile=lockfile)
        inputs = native.root.conanfile.dependencies.direct_host.values()
        assert tuple(Ref(package.ref.repr_notime()) for package in inputs) == (first.ref,)
        return native

    with patch.object(catalog._client, "export_package", side_effect=check_export):
        published = prepared._publish()
    assert Graph(catalog, published.ref).dependencies() == (second,)
    assert not lock.exists()


def test_prepared_upload_failure_can_be_retried_without_resolving_again(catalog: Catalog) -> None:
    ref = Ref.from_fields("soc", "local", "be", "report", "1.0")
    graph = Graph(catalog, LocalRecord(ref, {"report": True}))
    with (
        patch.object(catalog._client, "upload", side_effect=CatalogError("offline")),
        pytest.raises(CatalogError, match="offline"),
    ):
        graph._publish()
    with patch.object(
        catalog._client, "graph", side_effect=AssertionError("Must reuse resolution")
    ):
        first = graph._publish()
        assert graph._publish() == first


def test_prepared_publication_requires_a_local_root(catalog: Catalog) -> None:
    ref = Ref.from_fields("soc", "local", "be", "report", "1.0")
    published = catalog.publish(LocalRecord(ref))
    with pytest.raises(InvalidPackage, match="Only a local graph"):
        Graph(catalog, published.ref)._publish()
