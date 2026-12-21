"""Short CLI commands share working inputs and stage publication data once."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish, registry_refs
from vectra._internal.conan.types import NativeGraph
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError
from vectra.api.records import JSON, Ref


def test_publish_snapshots_before_conan_commands(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "report.txt"
    artifact.write_text("report")
    payload: dict[str, JSON] = {"original": True}
    local = PackageInput(
        Ref.from_fields("soc.top.be.default", "1.0"),
        payload,
        files={"report": artifact},
    )
    export = catalog._client.export_package

    def change_inputs(
        path: Path,
        *,
        lockfile: Path | None = None,
        output: Path | None = None,
        options: tuple[str, ...] = (),
    ) -> NativeGraph:
        local.payload = {"changed": True}
        local.files = {}
        payload.clear()
        return export(path, lockfile=lockfile, output=output, options=options)

    monkeypatch.setattr(catalog._client, "export_package", change_inputs)
    stored = publish(catalog, FIXTURE_RECIPE, local)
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
        path: Path,
        *,
        lockfile: Path | None = None,
        output: Path | None = None,
        options: tuple[str, ...] = (),
    ) -> NativeGraph:
        artifact.write_text("after")
        return export(path, lockfile=lockfile, output=output, options=options)

    with monkeypatch.context() as patch:
        patch.setattr(catalog._client, "export_package", change_file)
        with pytest.raises(CatalogError, match="prepare the package"):
            publish(catalog, FIXTURE_RECIPE, local)
    assert registry_refs(catalog, "soc.top.*/*#*") == ()
    published = publish(catalog, FIXTURE_RECIPE, local)
    assert published.files["report"].read_text() == "after"
