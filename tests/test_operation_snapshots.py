"""Short CLI commands share working inputs and stage publication data once."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_models import UserPayload
from vectra._internal.publication import PackageInput, publish
from vectra._internal.types import NativeGraph
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.query import SearchQuery
from vectra.api.records import Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_publish_snapshots_before_conan_commands(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "report.txt"
    artifact.write_text("report")
    payload = UserPayload({"original": True})
    local = PackageInput(
        Ref.from_fields("soc", "top", "be", "default", "1.0"),
        payload,
        files={"report": artifact},
    )
    export = catalog._client.export_package

    def change_inputs(
        path: Path, *, lockfile: Path | None = None, output: Path | None = None
    ) -> NativeGraph:
        local.payload = {"changed": True}
        local.files = {}
        payload.data = None
        return export(path, lockfile=lockfile, output=output)

    monkeypatch.setattr(catalog._client, "export_package", change_inputs)
    stored = publish(catalog, FIXTURE_RECIPE, local)
    assert payload.calls == 1
    assert stored.payload == {"original": True}
    assert stored.files["report"].read_text() == "report"
    assert catalog.get(stored.ref).payload == {"original": True}
    assert local.payload == {"changed": True} and local.files == {}


def test_changed_artifact_prevents_publication(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "report.txt"
    artifact.write_text("before")
    local = PackageInput(Ref("soc.top.be.report/1.0"), files={"report": artifact})
    export = catalog._client.export_package

    def change_file(
        path: Path, *, lockfile: Path | None = None, output: Path | None = None
    ) -> NativeGraph:
        artifact.write_text("after")
        return export(path, lockfile=lockfile, output=output)

    with monkeypatch.context() as patch:
        patch.setattr(catalog._client, "export_package", change_file)
        with pytest.raises(CatalogError, match="prepare the package"):
            publish(catalog, FIXTURE_RECIPE, local)
    assert catalog._search_refs(SearchQuery(component="top")) == ()
    published = publish(catalog, FIXTURE_RECIPE, local)
    assert published.files["report"].read_text() == "after"
