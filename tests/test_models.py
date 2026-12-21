"""One reference and record, with opaque consumer-defined content."""

from __future__ import annotations

import json
from collections.abc import Mapping
from math import inf, nan
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import JSON, Record, Ref


def test_stage_reference_preserves_version_and_revision() -> None:
    assert Ref.for_stage("demo-cpu", "dft-rtl", "1.0--beta#abc123") == Ref(
        "demo-cpu--dft-rtl/1.0--beta#abc123"
    )


@pytest.mark.parametrize(
    ("component", "stage", "version"),
    [("", "pnr", "1.0"), ("cpu--rtl", "pnr", "1.0"), ("cpu", "", "1.0"), ("cpu", "rtl", "1.0#")],
)
def test_invalid_stage_coordinates(component: str, stage: str, version: str) -> None:
    with pytest.raises(InvalidPackage):
        Ref.for_stage(component, stage, version)


def test_component_prefix_only_applies_to_the_package_name() -> None:
    assert Ref("demo-cpu--dft-rtl/1.0#abcd").component_name == "demo-cpu"
    assert Ref("sram-256x32/1.0--beta").component_name is None


@pytest.mark.parametrize("name", ["cpu--", "cpu---rtl", "cpu--rtl--extra"])
def test_invalid_component_separator(name: str) -> None:
    with pytest.raises(InvalidPackage, match="component--stage"):
        Ref(f"{name}/1.0")


def test_minimal_record() -> None:
    record = Record(Ref.from_fields("demo.core.release.default", "1.0"))
    assert record.payload is None
    assert json.loads(json.dumps(record.to_dict(), allow_nan=False))["ref"] == record.ref.to_dict()
    with pytest.raises(AttributeError):
        record.payload = 1  # type: ignore[misc]


@pytest.mark.parametrize("value", [nan, inf])
def test_nonfinite_numbers_cannot_be_written_as_json(value: float) -> None:
    with pytest.raises(ValueError):
        Record(Ref("nonfinite/1.0"), {"value": value})


def test_payload_is_frozen(catalog: Catalog) -> None:
    nested: list[JSON] = [1, {"ports": [2, 3]}]
    payload: JSON = {"nested": nested}
    publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("demo.core.release.default", "1.0"), payload),
    )
    nested.append(4)
    stored = catalog.get(Ref.from_fields("demo.core.release.default", "1.0"))
    assert isinstance(stored.payload, Mapping)
    assert stored.payload["nested"] == (1, {"ports": (2, 3)})
    with pytest.raises(TypeError):
        stored.payload["new"] = 1  # type: ignore[index]
    assert json.loads(json.dumps(stored.to_dict(), allow_nan=False))["payload"] == {
        "nested": [1, {"ports": [2, 3]}]
    }


def test_installed_paths_and_payload_are_detached_and_read_only(tmp_path: Path) -> None:
    paths = {"lib": str(tmp_path / "cpu.lib")}
    record = Record(
        Ref.from_fields("soc.cpu.rtl.default", "1.0"),
        payload={"external": paths},
        file_names=("report",),
        has_source=True,
    )._with_contents(source=tmp_path / "source", files={"report": tmp_path / "report.txt"})
    paths.clear()
    output = json.loads(json.dumps(record.to_dict(), allow_nan=False))
    assert output["source"] == str(record.source)
    assert output["files"] == {"report": str(tmp_path / "report.txt")}
    assert record.payload == {"external": {"lib": str(tmp_path / "cpu.lib")}}
    assert record.files["report"] == tmp_path / "report.txt"
    assert record.source == tmp_path / "source"
    with pytest.raises(TypeError):
        record.files["other"] = tmp_path  # type: ignore[index]
