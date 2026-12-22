"""Direct package publication, stored artifacts and Conan SCM capture."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from dulwich.repo import Repo

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import export_recipe, publish, registry_refs
from tests.graph_helpers import Graph
from tests.helpers import local_record, resolve_published
from tests.native_recipes import LocalRecipe
from vectra._internal.conan.types import declared_requirements
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.publication import PackageInput
from vectra._internal.publication.binary import pinned_runtime_names
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage, NotFound
from vectra.api.records import Record, Ref


@pytest.fixture
def packages(catalog: Catalog) -> Catalog:
    return catalog


def test_publish_dependencies_and_stored_files(packages: Catalog, tmp_path: Path) -> None:
    rtl = publish(
        packages,
        FIXTURE_RECIPE,
        local_record(Record(Ref.from_fields("soc.cpu.rtl.default", "1.0"))),
    )
    artifact = tmp_path / "cpu.lib"
    artifact.write_bytes(b"library(cpu) {}\n\x00")
    record = publish(
        packages,
        FIXTURE_RECIPE,
        local_record(
            Record(
                Ref.from_fields("soc.cpu.be.lib-lef", "4.0"),
                {"corner": "tt"},
            ),
            files={"timing/cpu.lib": artifact},
        ),
        dependencies=(rtl.ref,),
    )
    assert tuple(record.files) == ("timing/cpu.lib",)
    assert record.source is None
    assert packages.get(record.ref) == record
    assert Graph(packages, record.ref).dependencies() == (rtl,)
    assert tuple(sorted(resolve_published(packages, record.ref).edges)) == ((record.ref, rtl.ref),)
    artifact.unlink()
    content = packages.get(record.ref).files["timing/cpu.lib"]
    assert content.read_bytes() == b"library(cpu) {}\n\x00"
    assert packages.get(record.ref).files["timing/cpu.lib"] == content
    assert (
        publish(packages, FIXTURE_RECIPE, local_record(record), dependencies=(rtl.ref,)) == record
    )


def test_local_source_is_captured_once_outside_payload(packages: Catalog, checkout: Path) -> None:
    record = publish(
        packages,
        FIXTURE_RECIPE,
        local_record(
            Record(
                Ref.from_fields("soc.cpu.rtl.default", "1.0"),
                {"tool": "synthesis"},
            ),
            source=checkout,
        ),
    )
    assert record.payload == {"tool": "synthesis"}
    assert packages.get(record.ref) == record
    artifacts = packages.get(record.ref)
    assert artifacts.source is None
    assert artifacts.files == {}
    fetched = packages.get(record.ref, with_sources=True)
    assert fetched.source is not None
    assert _commit(fetched.source) == _commit(checkout)
    assert (fetched.source / "cpu.sv").read_text() == "module cpu; endmodule\n"
    assert fetched.source.is_relative_to(packages._client.home)
    shutil.rmtree(checkout)
    assert packages.get(record.ref, with_sources=True).source == fetched.source
    assert json.loads(json.dumps(record.to_dict(), allow_nan=False))["has_source"] is True
    assert "source" not in record.to_dict()


def test_pinned_source_round_trip_uses_conan_scm(checkout: Path, *, catalog: Catalog) -> None:
    catalog = Catalog(catalog._client.home)
    description = Record(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    record = publish(catalog, FIXTURE_RECIPE, local_record(description, source=checkout))
    folder = catalog._stored_recipe(record.ref).directory
    assert "exports_sources" not in (folder / "conanfile.py").read_text()
    data = yaml.safe_load((folder / "conandata.yml").read_text())
    assert set(data["vectra"]) == {"payload"}
    assert data["scm"]["commit"] == _commit(checkout)
    assert str(checkout) not in (folder / "conanfile.py").read_text()
    fetched = catalog.get(record.ref, with_sources=True)
    assert fetched.source is not None
    assert (fetched.source / "cpu.sv").is_file()
    changed = publish(catalog, FIXTURE_RECIPE, local_record(description), seed=True)
    assert changed.ref != record.ref
    assert catalog.get(record.ref, with_sources=True).source == fetched.source


def test_dirty_source_fails_before_publication(checkout: Path, *, catalog: Catalog) -> None:
    (checkout / "cpu.sv").write_text("uncommitted")
    catalog = Catalog(catalog._client.home)
    with pytest.raises(CatalogError, match="Could not prepare the package") as error:
        publish(
            catalog,
            FIXTURE_RECIPE,
            local_record(
                Record(Ref.from_fields("soc.cpu.rtl.default", "1.0")),
                source=checkout,
            ),
        )
    assert error.value.__cause__ is not None
    assert "dirty" in str(error.value.__cause__)
    assert not registry_refs(catalog)


@pytest.mark.parametrize("name", ["../escape", "/absolute"])
def test_copy_cannot_escape_package_directory(packages: Catalog, tmp_path: Path, name: str) -> None:
    artifact = tmp_path / "input.txt"
    artifact.write_text("input")
    with pytest.raises(InvalidPackage):
        publish(
            packages,
            FIXTURE_RECIPE,
            local_record(
                Record(Ref.from_fields("soc.cpu.be.lib-lef", "4.0")),
                files={name: artifact},
            ),
        )
    assert not registry_refs(packages)


@pytest.mark.parametrize("problem", ["missing", "directory", "overlap", "alias"])
def test_invalid_artifact_inputs_do_not_publish(
    packages: Catalog, tmp_path: Path, problem: str
) -> None:
    artifact = tmp_path / "input.txt"
    artifact.write_text("input")
    record = Record(Ref.from_fields("soc.cpu.be.lib-lef", "4.0"))
    files = {"a": artifact}
    if problem == "missing":
        files = {"a": tmp_path / "missing"}
    elif problem == "directory":
        files = {"a": tmp_path}
    elif problem == "overlap":
        files["a/b"] = artifact
    elif problem == "alias":
        files["./a"] = artifact
    with pytest.raises(InvalidPackage) as caught:
        record = publish(packages, FIXTURE_RECIPE, local_record(record, files=files))
    if problem == "missing":
        assert str(files["a"]) in str(caught.value)
        assert str(caught.value.__cause__) in str(caught.value)
    assert not registry_refs(packages)


@pytest.mark.parametrize("problem", ["missing", "file"])
def test_invalid_source_inputs_do_not_publish(
    packages: Catalog, tmp_path: Path, problem: str
) -> None:
    source_path = tmp_path / "checkout"
    record = Record(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    if problem == "file":
        source_path.write_text("not a checkout")
    with pytest.raises(InvalidPackage):
        record = publish(packages, FIXTURE_RECIPE, local_record(record, source=source_path))
    assert not registry_refs(packages)


def test_missing_content_and_record(packages: Catalog) -> None:
    record = Record(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    with pytest.raises(NotFound):
        packages.get(record.ref)
    record = publish(packages, FIXTURE_RECIPE, local_record(record))
    assert packages.get(record.ref).files == {}


def test_source_is_not_in_binary_and_requires_git_on_first_retrieval(
    packages: Catalog, checkout: Path
) -> None:
    record = publish(
        packages,
        FIXTURE_RECIPE,
        local_record(
            Record(Ref.from_fields("soc.cpu.rtl.default", "1.0")),
            source=checkout,
        ),
    )
    shutil.rmtree(checkout)
    assert packages.get(record.ref) == record
    result = packages.get(record.ref)
    assert result.source is None
    assert result.files == {}
    with pytest.raises(CatalogError):
        packages.get(record.ref, with_sources=True)


def _commit(checkout: Path) -> str:
    with Repo(checkout) as repo:
        return repo.head().decode()


def test_recipe_declares_requires_and_conandata_tracks_scm(
    catalog: Catalog, checkout: Path
) -> None:
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc.leaf.rtl.default", "1.0")),
    )
    parent = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0"), source=checkout),
        dependencies=(dependency.ref,),
    )
    recipe = catalog._stored_recipe(parent.ref)
    data = yaml.safe_load((recipe.directory / "conandata.yml").read_text())
    assert data["vectra"] == {"payload": None}
    assert not (recipe.directory / "record.json").exists()
    assert set(data) == {"scm", "requires", "vectra"}
    native = catalog._client.inspect_recipe(recipe.directory / "conanfile.py")
    assert declared_requirements(native) == (str(dependency.ref),)
    assert data["scm"]["commit"] == _commit(checkout)
    assert recipe.has_source
    assert Graph(catalog, parent.ref).dependencies() == (dependency,)
    assert data["requires"] == [str(dependency.ref)]
    assert "tests." not in (recipe.directory / "conanfile.py").read_text()
    assert catalog.get(parent.ref, with_sources=True).source is not None


def test_native_conan_private_names_do_not_become_vectra_inputs(
    catalog: Catalog, tmp_path: Path
) -> None:
    path = tmp_path / "conanfile.py"
    path.write_text("""from conan import ConanFile

class Foreign(ConanFile):
    name = "foreign"
    version = "1.0"
    _inputs = ["rtl/foo.v"]
    requires = "cells/1.0"
""")
    (tmp_path / "conandata.yml").write_text("pins: [Y1, Y2]\nfiles: [rtl/foo.v]\n")
    recipe = catalog._client.inspect_recipe(path)
    assert declared_requirements(recipe) == ("cells/1.0",)
    assert not pinned_runtime_names(recipe.conan_data)
    stored = StoredRecipe(tmp_path, reference="foreign/1.0#rev")
    assert stored.native and not stored.history.pins and not stored.inputs


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("pins", "invalid", "list of Vectra pins"),
        ("pins", ["Y1"], "package reference"),
        ("requires", "cells/1.0", "sequence of package references"),
    ],
)
def test_standalone_recipe_rejects_malformed_pin_data(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(ConanException, match=message):
        pinned_runtime_names({"vectra": {"payload": None}, field: value})


def test_native_conandata_requirements_can_be_inspected(catalog: Catalog, tmp_path: Path) -> None:
    record = PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    LocalRecipe(record).write(tmp_path)
    (tmp_path / "conanfile.py").write_text(
        "from conan import ConanFile\nclass Package(ConanFile):\n"
        "    def requirements(self):\n"
        "        for ref in self.conan_data['requires']:\n            self.requires(ref)\n"
    )
    data = {
        "requires": ["ordinary-library/1.0"],
        "scm": {"url": "managed-by-conan", "commit": "main", "extra": {"option": True}},
        "patches": [],
        "vectra": record._metadata(),
    }
    (tmp_path / "conandata.yml").write_text(yaml.safe_dump(data))
    recipe = StoredRecipe(tmp_path, reference=str(record.ref))
    native = catalog._client.inspect_recipe(tmp_path / "conanfile.py")
    assert declared_requirements(native) == ("ordinary-library/1.0",)
    assert recipe.has_source


@pytest.mark.parametrize("scm", [None, {}])
def test_absent_or_empty_scm_does_not_request_sources(
    tmp_path: Path, scm: dict[str, object] | None
) -> None:
    record = PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    LocalRecipe(record).write(tmp_path)
    (tmp_path / "conandata.yml").write_text(
        yaml.safe_dump({"scm": scm, "vectra": record._metadata()})
    )
    assert not StoredRecipe(tmp_path, reference=str(record.ref)).has_source


def test_conan_reports_missing_scm_coordinates_when_sources_are_requested(
    catalog: Catalog, checkout: Path
) -> None:
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0"), source=checkout),
    )
    folder = catalog._stored_recipe(record.ref).directory
    data_path = folder / "conandata.yml"
    data = yaml.safe_load(data_path.read_text())
    data["scm"] = {"commit": "HEAD"}
    data_path.write_text(yaml.safe_dump(data))
    assert catalog.get(record.ref) == record
    with pytest.raises(CatalogError, match="Could not retrieve package contents") as error:
        catalog.get(record.ref, with_sources=True)
    assert str(record.ref) in str(error.value)
    assert "KeyError: 'url'" in str(error.value)
    assert error.value.__cause__ is not None


def test_conan_reports_invalid_requires_during_resolution(catalog: Catalog, tmp_path: Path) -> None:
    record = PackageInput(Ref.from_fields("soc.cpu.rtl.default", "1.0"))
    LocalRecipe(record, ("not-a-reference",)).write(tmp_path)
    assert StoredRecipe(tmp_path, reference=str(record.ref)).record.ref == record.ref
    with pytest.raises(CatalogError, match="not-a-reference is not a valid recipe reference"):
        catalog._client.graph(tmp_path)


def test_exported_recipe_omits_publisher_paths_and_has_stable_revision(
    catalog: Catalog, checkout: Path, tmp_path: Path, *, git_origin: Path
) -> None:
    relocated = tmp_path / "publisher's rtl checkout"
    shutil.copytree(checkout, relocated)
    ref = Ref.from_fields("soc.cpu.rtl.default", "1.0")
    first = tmp_path / "first-recipe"
    second = tmp_path / "second-recipe"
    LocalRecipe(PackageInput(ref, source=checkout)).write(first)
    LocalRecipe(PackageInput(ref, source=relocated)).write(second)
    assert str(relocated) not in (second / "conanfile.py").read_text()
    assert (second / "source-path.txt").read_text() == str(relocated)
    assert (
        catalog._client.export_package(first).root.ref
        == catalog._client.export_package(second).root.ref
    )
    catalog._client.upload(export_recipe(catalog, first))
    stored = catalog._stored_recipe(ref)
    assert "package_type" not in (stored.directory / "conanfile.py").read_text()
    assert str(checkout) not in (stored.directory / "conanfile.py").read_text()
    assert str(relocated) not in (stored.directory / "conanfile.py").read_text()
    assert not (stored.directory / "source-path.txt").exists()
    assert stored.has_source and git_origin.is_dir()
    shutil.rmtree(checkout)
    shutil.rmtree(relocated)
    fetched = catalog.get(ref, with_sources=True)
    assert fetched.source is not None and (fetched.source / "cpu.sv").is_file()
