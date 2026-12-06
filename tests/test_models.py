"""One reference and record, with opaque consumer-defined content."""

from __future__ import annotations

import json
from collections.abc import Mapping

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.helpers import local_record
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.records import JSON, Record, Ref


def test_minimal_record() -> None:
    record = Record(Ref.from_fields("demo", "core", "release", "default", "1.0"))
    assert record.payload is None
    assert json.loads(json.dumps(record.to_dict(), allow_nan=False))["ref"] == record.ref.to_dict()
    with pytest.raises(AttributeError):
        record.payload = 1  # type: ignore[misc]


@pytest.mark.parametrize("value", [None, True, 12, "custom", [1, {"size": -10}], {"schema": False}])
def test_any_json_payload_roundtrips(catalog: Catalog, value: JSON) -> None:
    record = Record(
        Ref.from_fields("demo", "opaque", "release", "default", "1.0"),
        value,
    )
    record = publish(catalog, FIXTURE_RECIPE, local_record(record))
    stored = catalog.get(Ref.from_fields(**record.ref.to_dict()))
    assert stored == record


def test_payload_is_frozen(catalog: Catalog) -> None:
    nested: list[JSON] = [1, {"ports": [2, 3]}]
    payload: JSON = {"nested": nested}
    publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("demo", "core", "release", "default", "1.0"), payload),
    )
    nested.append(4)
    stored = catalog.get(Ref.from_fields("demo", "core", "release", "default", "1.0"))
    assert isinstance(stored.payload, Mapping)
    assert stored.payload["nested"] == (1, {"ports": (2, 3)})
    with pytest.raises(TypeError):
        stored.payload["new"] = 1  # type: ignore[index]
    assert json.loads(json.dumps(stored.to_dict(), allow_nan=False))["payload"] == {
        "nested": [1, {"ports": [2, 3]}]
    }
