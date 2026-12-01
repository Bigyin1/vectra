"""Local inputs and registry snapshots expose different operations and paths."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vectra._internal.recipe import LocalRecipe, StoredRecipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.query import SearchQuery
from vectra.api.records import LocalRecord, Record, Ref
from vectra.testing.catalog import FIXTURE_RECIPE


def test_files_are_available_on_fetch_and_source_is_optional(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    artifact = tmp_path / "cpu.lib"
    artifact.write_text("library(cpu) {}")
    local = LocalRecord(
        Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"),
        payload={"lef": str(tmp_path / "mounted/cpu.lef")},
        source=checkout,
        files={"timing.lib": artifact},
    )
    published = catalog.publish(FIXTURE_RECIPE, local)
    assert isinstance(published, Record)
    assert not hasattr(published, "scm")
    assert "scm" not in published.to_dict()
    assert published.files["timing.lib"].read_text() == artifact.read_text()
    fetched = catalog.get(published.ref)
    assert fetched.files["timing.lib"].read_text() == artifact.read_text()
    materialized = catalog.get_with_sources(fetched.ref)
    assert isinstance(materialized, Record)
    assert materialized.source is not None
    assert (materialized.source / "cpu.sv").is_file()
    assert materialized.files["timing.lib"].read_text() == artifact.read_text()
    assert materialized.payload == local.payload
    assert not hasattr(local, "materialize")
    assert not hasattr(materialized, "materialize")


def test_payload_only_record_does_not_install_a_binary(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = {"lib": str(tmp_path / "not-mounted-yet/cpu.lib")}
    record = catalog.publish(
        FIXTURE_RECIPE,
        LocalRecord(
            Ref.from_fields("soc", "cpu", "be", "lib-lef", "4.0"),
            payload={"paths": paths},
        ),
    )
    operations: list[str] = []
    run = catalog._client.run

    def track(*arguments: str) -> object:
        operations.append(arguments[0])
        return run(*arguments)

    monkeypatch.setattr(catalog._client, "run", track)
    for fetch in (catalog.get, catalog.get_with_sources):
        local = fetch(record.ref)
        assert local.payload == {"paths": paths}
        assert local.files == {}
        assert local.source is None
    assert "install" not in operations


def test_published_record_is_not_a_local_publication_input(catalog: Catalog) -> None:
    record = Record(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))
    with pytest.raises(InvalidPackage, match="LocalRecord"):
        catalog.publish(FIXTURE_RECIPE, record)  # type: ignore[arg-type]  # Deliberate contract misuse.
    assert catalog.search(SearchQuery()) == ()


def test_local_metadata_uses_names_and_record_decodes_package_paths(tmp_path: Path) -> None:
    local = LocalRecord(
        Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"),
        payload={"lef": str(tmp_path / "nfs/cpu.lef")},
        source=tmp_path / "working-tree",
        files={"timing/cpu.lib": tmp_path / "output.lib"},
    )
    metadata = local.to_json()
    assert "working-tree" not in metadata
    assert "output.lib" not in metadata
    local.source = None
    LocalRecipe(local, recipe_file=FIXTURE_RECIPE).write(tmp_path / "downloaded")
    record = StoredRecipe(tmp_path / "downloaded", reference=str(local.ref)).record
    assert record.file_names == ("timing/cpu.lib",)
    assert not record.files and record.source is None
    assert record.payload == local.payload
    assert not record.has_source


def test_published_coordinates_with_legacy_view_are_read_as_team(tmp_path: Path) -> None:
    ref = Ref("soc.cpu.be.lib-lef/1.0")
    record = LocalRecord(ref)
    LocalRecipe(record, recipe_file=FIXTURE_RECIPE).write(tmp_path)
    metadata = tmp_path / "record.json"
    value = json.loads(metadata.read_text())
    value["ref"]["view"] = value["ref"].pop("team")
    metadata.write_text(json.dumps(value))

    stored = StoredRecipe(tmp_path, reference=str(ref)).record
    assert stored.ref.team == "be"
    assert stored.ref.to_dict() == {
        "namespace": "soc",
        "component": "cpu",
        "team": "be",
        "type": "lib-lef",
        "version": "1.0",
    }


@pytest.mark.parametrize("field", ["source", "source_path", "scm"])
def test_package_source_metadata_belongs_to_conan(tmp_path: Path, field: str) -> None:
    local = LocalRecord(Ref.from_fields("soc", "cpu", "rtl", "default", "1.0"))
    value = json.loads(local.to_json())
    value[field] = "unexpected"
    LocalRecipe(local, recipe_file=FIXTURE_RECIPE).write(tmp_path)
    (tmp_path / "record.json").write_text(json.dumps(value))
    with pytest.raises(InvalidPackage, match="Conan SCM"):
        StoredRecipe(tmp_path, reference=str(local.ref))
