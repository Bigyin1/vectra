"""The stored envelope is typed; resources and metadata are opaque JSON."""

from __future__ import annotations

import json

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.helpers import content, local_record, release, run
from vectra._internal.publication import PackageInput
from vectra._internal.stages import StageLock
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, Record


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
    )
    execution = Record(run("run").ref, resources)
    original = tuple(
        publish(catalog, FIXTURE_RECIPE, local_record(record)) for record in (a, execution)
    )
    records = tuple(catalog.info(record.ref) for record in original)
    assert records == original
    assert tuple(json.dumps(record.payload, allow_nan=False) for record in records) == tuple(
        json.dumps(record.payload, allow_nan=False) for record in original
    )
    with pytest.raises(TypeError):
        content(records[0])["new"] = True  # type: ignore[index]


@pytest.mark.parametrize("payload", ["{", "null", "[]", "{}", '[["metadata", {}]]'])
def test_invalid_envelopes(payload: str, *, catalog: Catalog) -> None:
    record = publish(catalog, FIXTURE_RECIPE, local_record(release("broken")))
    directory = catalog._client.cache_path(str(record.ref))
    (directory / "conandata.yml").write_text(f"vectra: {payload}\n")
    with pytest.raises(InvalidPackage):
        catalog.info(record.ref)


def test_publication_keeps_self_contained_snapshot() -> None:
    lock = StageLock(components={})
    package = PackageInput(release("unit").ref, primary=True, stage_lock=lock)
    assert package._metadata() == {
        "payload": None,
        "primary": True,
        "stage_lock": {"version": 2, "components": {}},
    }
