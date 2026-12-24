"""Project graphs own opaque Conan lockfiles outside published packages."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixture_catalog import FIXTURE_RECIPE
from tests.fixture_publication import publish
from tests.graph_helpers import Graph
from tests.helpers import local_record
from vectra._internal.errors import CatalogError, InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Record, Ref
from vectra._internal.publication import PackageInput


def test_project_lock_pins_publication_and_installation(
    tmp_path: Path, *, catalog: Catalog
) -> None:
    catalog = Catalog(catalog._client.home)
    dependency = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref("soc.cpu.rtl/1.0"), pkg_types=("fixture",))),
    )
    artifact = tmp_path / "cpu.lib"
    artifact.write_text("library(cpu) {}")
    project = Graph(
        catalog,
        PackageInput(Ref("soc.cpu.be.lib-lef/4.0"), pkg_types=("fixture",)),
        dependencies=(dependency.ref,),
    )
    lockfile = project.create_lockfile(tmp_path / "project/conan.lock")
    original_lock = lockfile.read_bytes()
    local = PackageInput(project.root_ref, pkg_types=("fixture",))
    record = publish(
        catalog,
        FIXTURE_RECIPE,
        replace(local, files={"cpu.lib": artifact}),
        dependencies=project.requirements,
        lockfile=lockfile,
    )
    assert tuple(record.files) == ("cpu.lib",)
    recipe = catalog._package(project.root_ref).recipe().directory
    assert not (recipe / "conan.lock").exists()
    assert tuple(sorted(project.edges)) == ((project.root_ref, dependency.ref),)
    installed = catalog.get(record.ref)
    assert installed.files["cpu.lib"].read_text() == artifact.read_text()
    assert "conan.lock" not in installed.files
    assert lockfile.read_bytes() == original_lock
    Graph(catalog, record.ref).create_lockfile(tmp_path / "stored.lock")
    assert Graph(catalog, record.ref, lockfile=tmp_path / "stored.lock").records


@pytest.mark.parametrize(
    "damage,exception",
    [("incomplete", InvalidPackage), ("malformed", CatalogError)],
)
def test_conan_validates_the_supplied_project_lockfile(
    tmp_path: Path, damage: str, exception: type[Exception], *, catalog: Catalog
) -> None:
    catalog = Catalog(catalog._client.home)
    rtl = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref("soc.cpu.rtl/1.0"), pkg_types=("fixture",))),
    )
    macro = publish(
        catalog,
        FIXTURE_RECIPE,
        local_record(Record(Ref("soc.cpu.be.lib-lef/4.0"), pkg_types=("fixture",))),
        dependencies=(rtl.ref,),
    )
    project = Graph(catalog, local_record(macro), dependencies=(rtl.ref,))
    lockfile = project.create_lockfile(tmp_path / "project/conan.lock")
    if damage == "incomplete":
        catalog._client.run(
            "lock",
            "remove",
            "--requires=soc.cpu.rtl/*",
            "--lockfile",
            str(lockfile),
            "--lockfile-out",
            str(lockfile),
        )
    else:
        lockfile.write_text("not a Conan lockfile\n")
    local = PackageInput(project.root_ref, pkg_types=("fixture",))
    with pytest.raises(exception):
        Graph(catalog, local, dependencies=project.requirements, lockfile=lockfile)
    assert catalog.get(macro.ref) == macro


def test_empty_project_lockfile(tmp_path: Path, *, catalog: Catalog) -> None:
    catalog = Catalog(catalog._client.home)
    root = Record(Ref("soc.root.rtl/1.0"), pkg_types=("fixture",))
    project = Graph(catalog, local_record(root))
    lockfile = project.create_lockfile(tmp_path / "empty/conan.lock")
    empty_lock = lockfile.read_bytes()
    root = publish(catalog, FIXTURE_RECIPE, local_record(root), lockfile=lockfile)
    assert project.root_ref == root.ref.without_revision() and project.records == ()
    consumer = Record(Ref("soc.consumer.rtl/1.0"), pkg_types=("fixture",))
    Graph(catalog, local_record(consumer), dependencies=(root.ref,)).create_lockfile(lockfile)
    project.create_lockfile(lockfile)
    assert lockfile.read_bytes() == empty_lock


@pytest.mark.parametrize("published", [False, True])
def test_explicit_lockfile_must_exist(catalog: Catalog, tmp_path: Path, published: bool) -> None:
    dependency = PackageInput(Ref("soc.cpu.rtl/1.0"), pkg_types=("fixture",))
    first = publish(catalog, FIXTURE_RECIPE, dependency)
    root = (
        dependency.ref
        if published
        else PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",))
    )
    requirements = () if published else (dependency.ref,)
    path = tmp_path / "new-project/project.lock"
    with pytest.raises(InvalidPackage, match="Lockfile doesn't exist"):
        Graph(catalog, root, dependencies=requirements, lockfile=path)
    assert not path.exists()
    Graph(catalog, root, dependencies=requirements).create_lockfile(path)
    dependency.payload = {"generation": 2}
    second = publish(catalog, FIXTURE_RECIPE, dependency, seed=True)
    assert second.ref != first.ref
    assert (
        Graph(catalog, root, dependencies=requirements, lockfile=path).info(dependency.ref).ref
        == first.ref
    )


def test_an_existing_directory_cannot_be_ignored_as_a_missing_lockfile(
    catalog: Catalog, tmp_path: Path
) -> None:
    with pytest.raises(CatalogError):
        Graph(
            catalog, PackageInput(Ref("soc.top.rtl/1.0"), pkg_types=("fixture",)), lockfile=tmp_path
        )
