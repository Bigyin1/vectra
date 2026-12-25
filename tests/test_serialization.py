"""The stored envelope is typed; resources and metadata are opaque JSON."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.helpers import content, local_record, release, run
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.artifacts import Artifacts
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import JSON, Record, Ref


def test_registry_roundtrip_preserves_content_and_nested_immutability(*, catalog: Catalog) -> None:
    resources: tuple[JSON, ...] = (
        {"provider": "custom", "version": False, "nested": [{"ports": [1, 2]}]},
        "user-owned reference",
        None,
    )
    a = Record(
        release("source").ref,
        payload={
            "resources": resources,
            "numbers": [1, 1.0, -0.0, False, True, 2**100],
            "unicode": "Содержимое 💡",
        },
        pkg_types=("fixture",),
    )
    execution = Record(run("run").ref, resources, pkg_types=("fixture",))
    original = tuple(
        publish(catalog, FIXTURE_RECIPE, local_record(record)) for record in (a, execution)
    )
    records = tuple(catalog.published_recipe(record.ref).record for record in original)
    assert records == original
    assert tuple(json.dumps(record.payload, allow_nan=False) for record in records) == tuple(
        json.dumps(record.payload, allow_nan=False) for record in original
    )
    with pytest.raises(TypeError):
        content(records[0])["new"] = True  # type: ignore[index]


@pytest.mark.parametrize("payload", ["{", "[]", "{}"])
def test_invalid_envelopes(payload: str, *, catalog: Catalog) -> None:
    record = publish(catalog, FIXTURE_RECIPE, local_record(release("broken")))
    directory = catalog._client.cache_path(str(record.ref))
    (directory / "conandata.yml").write_text(f"vectra: {payload}\n")
    with pytest.raises(InvalidPackage):
        catalog.published_recipe(record.ref)


def test_minimal_record() -> None:
    record = Record(Ref("demo.core.release/1.0"), pkg_types=("fixture",))
    assert record.payload is None
    assert json.loads(json.dumps(record.to_dict(), allow_nan=False))["ref"] == record.ref.to_dict()
    with pytest.raises(AttributeError):
        record.payload = 1  # type: ignore[misc]


def test_installed_paths_and_payload_are_detached_and_read_only(tmp_path: Path) -> None:
    paths = {"lib": str(tmp_path / "cpu.lib")}
    record = Record(
        Ref("soc.cpu.rtl/1.0"),
        payload={"external": paths},
        artifacts=Artifacts(("report",)),
        has_source=True,
        pkg_types=("fixture",),
    ).with_contents(source=tmp_path / "source", files={"report": tmp_path / "report.txt"})
    paths.clear()
    output = json.loads(json.dumps(record.to_dict(), allow_nan=False))
    assert output["source"] == str(record.source)
    assert output["files"] == {"report": str(tmp_path / "report.txt")}
    assert record.payload == {"external": {"lib": str(tmp_path / "cpu.lib")}}
    assert record.files["report"] == tmp_path / "report.txt"
    assert record.source == tmp_path / "source"
    with pytest.raises(TypeError):
        record.files["other"] = tmp_path  # type: ignore[index]
