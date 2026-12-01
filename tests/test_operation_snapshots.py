"""Short CLI commands share working inputs and stage publication data once."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_models import UserPayload
from vectra._internal.types import NativeGraph
from vectra.api.catalog import Catalog
from vectra.api.records import LocalRecord, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_publish_snapshots_before_conan_commands(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "report.txt"
    artifact.write_text("report")
    payload = UserPayload({"original": True})
    local = LocalRecord(
        Ref.from_fields("soc", "top", "be", "default", "1.0"),
        payload,
        files={"report": artifact},
    )
    export = catalog._client.export_package

    def change_inputs(directory: Path, *, lockfile: Path | None = None) -> NativeGraph:
        local.payload = {"changed": True}
        local.files = {}
        payload.data = None
        return export(directory, lockfile=lockfile)

    monkeypatch.setattr(catalog._client, "export_package", change_inputs)
    stored = catalog.publish(FIXTURE_RECIPE, local)
    assert payload.calls == 1
    assert stored.payload == {"original": True}
    assert stored.files["report"].read_text() == "report"
    assert catalog.get(stored.ref).payload == {"original": True}
    assert local.payload == {"changed": True} and local.files == {}
