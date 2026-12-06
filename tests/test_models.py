"""One reference and record, with opaque consumer-defined content."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

import pytest

from tests.helpers import local_record
from vectra._internal.publication import PackageInput, publish
from vectra.api.catalog import Catalog
from vectra.api.query import SearchQuery
from vectra.api.records import JSON, JSONSerializable, Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


@dataclass
class UserPayload:
    data: JSON
    calls: int = 0

    def to_json(self) -> str:
        self.calls += 1
        return json.dumps(self.data)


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
        UserPayload(value),
    )
    record = publish(catalog, FIXTURE_RECIPE, local_record(record))
    stored = catalog.get(Ref.from_fields(**record.ref.to_dict()))
    assert stored == record
    assert not isinstance(stored.payload, JSONSerializable)


def test_custom_payload_is_serialized_once_and_frozen(catalog: Catalog) -> None:
    nested: list[JSON] = [1, {"ports": [2, 3]}]
    payload = UserPayload({"nested": nested})
    publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("demo", "core", "release", "default", "1.0"), payload),
    )
    assert payload.calls == 1
    nested.append(4)
    stored = catalog.get(Ref.from_fields("demo", "core", "release", "default", "1.0"))
    assert isinstance(stored.payload, Mapping)
    assert stored.payload["nested"] == (1, {"ports": (2, 3)})
    with pytest.raises(TypeError):
        stored.payload["new"] = 1  # type: ignore[index]
    assert json.loads(json.dumps(stored.to_dict(), allow_nan=False))["payload"] == {
        "nested": [1, {"ports": [2, 3]}]
    }


def test_invalid_custom_payload_does_not_publish_any_records(catalog: Catalog) -> None:
    class InvalidPayload:
        def to_json(self) -> str:
            return "{"

    with pytest.raises(json.JSONDecodeError):
        publish(
            catalog,
            FIXTURE_RECIPE,
            local_record(
                Record(
                    Ref.from_fields("demo", "invalid", "release", "default", "1.0"),
                    InvalidPayload(),
                )
            ),
        )
    assert not catalog.search(SearchQuery())
