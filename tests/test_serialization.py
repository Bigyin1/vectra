"""The stored envelope is typed; resources and metadata are opaque JSON."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.helpers import local_record
from vectra._internal.packages.metadata import InterfaceData
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, Record, Ref


@pytest.mark.parametrize(
    ("history", "message"),
    [
        ({"built_with": ["lib/1.0#rev:id"]}, "Republish"),
        ({"upstream_pins": {"lib": "lib/1.0#rev:id"}}, "Republish"),
        ({"pins": [{"ref": "lib/1.0", "package_id": "id"}]}, "exact recipe revision"),
        ({"pins": [{"ref": "lib/1.0#rev", "package_id": "id"}] * 2}, "Duplicate pin"),
        ({"pin_sources": {"unknown": {}}}, "Unknown pin"),
        (
            {
                "pins": [{"ref": "lib/1.0#rev", "package_id": "id"}],
                "pin_sources": {"lib": {".": {"via": ["other/1.0#rev:id"]}}},
            },
            "Invalid pin source edge",
        ),
        (
            {
                "pins": [{"ref": "lib/1.0#rev", "package_id": "id"}],
                "build_inputs": [{"ref": "rtl/1.0#rev", "package_id": "id", "direct": True}],
                "pin_sources": {
                    "lib": {
                        ".": {"via": ["rtl/1.0#rev:id"]},
                        "rtl/1.0#rev:id": {"via": ["rtl/1.0#rev:id"]},
                    }
                },
            },
            "cycle",
        ),
        ({"build_inputs": [{"ref": "lib/1.0#rev", "package_id": "id"}]}, "direct"),
        (
            {"build_inputs": [{"ref": "lib/1.0#rev", "package_id": "id", "direct": True}] * 2},
            "Duplicate build input",
        ),
    ],
)
def test_invalid_build_history_names_the_package(
    tmp_path: Path, history: dict[str, object], message: str
) -> None:
    data = {"vectra": {"payload": None}, **history}
    (tmp_path / "conandata.yml").write_text(json.dumps(data))
    with pytest.raises(InvalidPackage, match=rf"(?s)design/1\.0#rev.*{message}"):
        StoredRecipe(tmp_path, reference="design/1.0#rev")


def test_registry_roundtrip_preserves_content_and_nested_immutability(*, catalog: Catalog) -> None:
    resources: tuple[JSON, ...] = (
        {"provider": "custom", "version": False, "nested": [{"ports": [1, 2]}]},
        "user-owned reference",
        None,
    )
    a = Record(
        Ref("source/1.0"),
        payload={
            "resources": resources,
            "numbers": [1, 1.0, -0.0, False, True, 2**100],
            "started_at": "any user format",
            "external": {"lib": "/unmounted/lib"},
            "unicode": "Содержимое 💡",
        },
    )
    execution = Record(Ref("action/1.0"), resources)
    original = tuple(
        publish(catalog, FIXTURE_RECIPE, local_record(record)) for record in (a, execution)
    )
    records = tuple(catalog.info(record.ref) for record in original)
    assert records == original
    assert tuple(json.dumps(record.payload, allow_nan=False) for record in records) == tuple(
        json.dumps(record.payload, allow_nan=False) for record in original
    )
    payload = records[0].payload
    assert isinstance(payload, Mapping)
    with pytest.raises(TypeError):
        payload["new"] = True  # type: ignore[index]


@pytest.mark.parametrize("payload", ["null", "[]", "{}"])
def test_invalid_envelopes(payload: str, *, catalog: Catalog) -> None:
    record = publish(catalog, FIXTURE_RECIPE, PackageInput(Ref("broken/1.0")))
    directory = catalog._client.cache_path(str(record.ref))
    (directory / "conandata.yml").write_text(f"vectra: {payload}\n")
    with pytest.raises(InvalidPackage):
        catalog.info(record.ref)


def test_publication_only_records_the_result_contract() -> None:
    package = PackageInput(Ref("unit/1.0"), interfaces={"test.unit": InterfaceData(version="1.1")})
    assert package._metadata() == {
        "payload": None,
        "interfaces": {"test.unit": {"version": "1.1"}},
    }
