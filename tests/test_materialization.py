"""Local inputs and registry snapshots expose different operations and paths."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.native_recipes import LocalRecipe
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput


def test_files_are_available_on_fetch_and_source_is_optional(
    catalog: Catalog, checkout: Path, tmp_path: Path
) -> None:
    artifact = tmp_path / "cpu.lib"
    artifact.write_text("library(cpu) {}")
    local = PackageInput(
        Ref("soc.cpu.rtl/1.0"),
        payload={"lef": str(tmp_path / "mounted/cpu.lef")},
        source=checkout,
        files={"timing.lib": artifact},
        pkg_types=("fixture",),
    )
    published = publish(catalog, FIXTURE_RECIPE, local)
    assert isinstance(published, Record)
    assert not hasattr(published, "scm")
    assert "scm" not in published.to_dict()
    assert published.files["timing.lib"].read_text() == artifact.read_text()
    fetched = catalog.get(published.ref)
    assert fetched.files["timing.lib"].read_text() == artifact.read_text()
    materialized = catalog.get(fetched.ref, with_sources=True)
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
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(
            Ref("soc.cpu.be.lib-lef/4.0"), payload={"paths": paths}, pkg_types=("fixture",)
        ),
    )
    operations: list[str] = []
    run = catalog._client.run

    def track(*arguments: str) -> object:
        operations.append(arguments[0])
        return run(*arguments)

    monkeypatch.setattr(catalog._client, "run", track)
    for with_sources in (False, True):
        local = catalog.get(record.ref, with_sources=with_sources)
        assert local.payload == {"paths": paths}
        assert local.files == {}
        assert local.source is None
    assert "install" not in operations


def test_local_metadata_uses_names_and_record_decodes_package_paths(tmp_path: Path) -> None:
    local = PackageInput(
        Ref("soc.cpu.rtl/1.0"),
        payload={"lef": str(tmp_path / "nfs/cpu.lef")},
        source=tmp_path / "working-tree",
        files={"timing/cpu.lib": tmp_path / "output.lib"},
        pkg_types=("fixture",),
    )
    assert local._metadata() == {
        "pkg_types": ["fixture"],
        "payload": local.payload,
        "files": ["timing/cpu.lib"],
    }
    local.source = None
    LocalRecipe(local).write(tmp_path / "downloaded")
    record = StoredRecipe(tmp_path / "downloaded", reference=str(local.ref)).record
    assert record.file_names == ("timing/cpu.lib",)
    assert not record.files and record.source is None
    assert record.payload == local.payload
    assert not record.has_source


def test_published_coordinates_come_from_conan(tmp_path: Path) -> None:
    ref = Ref("soc.cpu.be.lib-lef/1.0")
    record = PackageInput(ref, pkg_types=("fixture",))
    LocalRecipe(record).write(tmp_path)

    stored = StoredRecipe(tmp_path, reference=str(ref)).record
    assert stored.ref.to_dict() == {"name": "soc.cpu.be.lib-lef", "version": "1.0"}


@pytest.mark.parametrize("field", ["source", "source_path", "scm"])
def test_package_source_metadata_belongs_to_conan(tmp_path: Path, field: str) -> None:
    local = PackageInput(Ref("soc.cpu.rtl/1.0"), pkg_types=("fixture",))
    LocalRecipe(local).write(tmp_path)
    path = tmp_path / "conandata.yml"
    data = yaml.safe_load(path.read_text())
    data["vectra"][field] = "unexpected"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(InvalidPackage, match="Conan SCM"):
        StoredRecipe(tmp_path, reference=str(local.ref))


def test_invalid_directory_role_reports_the_recipe_when_read(tmp_path: Path) -> None:
    with pytest.raises(
        InvalidPackage, match=r"Invalid published artifacts for demo\.soc\.dft\.output/1\.3"
    ):
        StoredRecipe(
            tmp_path,
            reference="demo.soc.dft.output/1.3",
            conan_data={
                "vectra": {
                    "pkg_types": ["dft-rtl"],
                    "payload": None,
                    "roles": {"dft_rtl": {"directory": 42}},
                }
            },
        )


def test_untyped_releases_need_republication(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="Republish"):
        StoredRecipe(tmp_path, reference="core/1.0", conan_data={"vectra": {"payload": None}})
